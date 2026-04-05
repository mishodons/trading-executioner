from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from typing import Optional

from core.config import settings
from core.models import (
    AuditEvent,
    Setup,
    SetupState,
    ACTIVE_STATES,
    TERMINAL_STATES,
)

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None


def _get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(
            settings.database_path,
            check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES,
            timeout=15,
        )
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.commit()
    return _conn


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS setups (
    id                  TEXT PRIMARY KEY,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    symbol              TEXT NOT NULL,
    side                TEXT NOT NULL,
    liquidity_level     REAL NOT NULL,
    dollar_risk         REAL NOT NULL,
    state               TEXT NOT NULL,
    wick_extreme        REAL,
    validity_candle     TEXT,
    entry_price_actual  REAL,
    stop_price          REAL,
    position_size       REAL,
    tp1_price           REAL,
    tp2_price           REAL,
    tp3_price           REAL,
    tp1_size            REAL,
    tp2_size            REAL,
    tp3_size            REAL,
    tp1_hit             INTEGER NOT NULL DEFAULT 0,
    tp2_hit             INTEGER NOT NULL DEFAULT 0,
    tp3_hit             INTEGER NOT NULL DEFAULT 0,
    hl_order_id_entry   TEXT,
    hl_order_id_sl      TEXT,
    hl_order_id_tp1     TEXT,
    hl_order_id_tp2     TEXT,
    hl_order_id_tp3     TEXT,
    realized_pnl        REAL,
    armed_at            TEXT,
    triggered_at        TEXT,
    filled_at           TEXT,
    closed_at           TEXT,
    paper_mode          INTEGER NOT NULL DEFAULT 1,
    error_message       TEXT,
    meta                TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT NOT NULL,
    setup_id    TEXT,
    event_type  TEXT NOT NULL,
    from_state  TEXT,
    to_state    TEXT,
    payload     TEXT,
    source      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_state (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_setups_state      ON setups(state);
CREATE INDEX IF NOT EXISTS idx_setups_symbol     ON setups(symbol);
CREATE INDEX IF NOT EXISTS idx_audit_setup_id    ON audit_log(setup_id);
CREATE INDEX IF NOT EXISTS idx_audit_timestamp   ON audit_log(timestamp);
"""


def initialize_db() -> None:
    conn = _get_conn()
    with _lock:
        conn.executescript(_SCHEMA)
        conn.commit()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _dt(val: Optional[str]) -> Optional[datetime]:
    if val is None:
        return None
    return datetime.fromisoformat(val)


def _row_to_setup(row: sqlite3.Row) -> Setup:
    d = dict(row)
    # Convert ISO strings → datetime
    for field in ("created_at", "updated_at", "validity_candle",
                  "armed_at", "triggered_at", "filled_at", "closed_at"):
        d[field] = _dt(d.get(field))
    # Convert int bools
    d["tp1_hit"] = bool(d.get("tp1_hit", 0))
    d["tp2_hit"] = bool(d.get("tp2_hit", 0))
    d["tp3_hit"] = bool(d.get("tp3_hit", 0))
    d["paper_mode"] = bool(d.get("paper_mode", 1))
    # JSON meta
    meta_raw = d.get("meta")
    d["meta"] = json.loads(meta_raw) if meta_raw else None
    return Setup(**d)


def _setup_to_params(s: Setup) -> dict:
    def fmt(val):
        if isinstance(val, datetime):
            return val.isoformat()
        return val

    return {
        "id": s.id,
        "created_at": fmt(s.created_at),
        "updated_at": fmt(s.updated_at),
        "symbol": s.symbol,
        "side": s.side if isinstance(s.side, str) else s.side.value,
        "liquidity_level": s.liquidity_level,
        "dollar_risk": s.dollar_risk,
        "state": s.state if isinstance(s.state, str) else s.state.value,
        "wick_extreme": s.wick_extreme,
        "validity_candle": fmt(s.validity_candle),
        "entry_price_actual": s.entry_price_actual,
        "stop_price": s.stop_price,
        "position_size": s.position_size,
        "tp1_price": s.tp1_price,
        "tp2_price": s.tp2_price,
        "tp3_price": s.tp3_price,
        "tp1_size": s.tp1_size,
        "tp2_size": s.tp2_size,
        "tp3_size": s.tp3_size,
        "tp1_hit": int(s.tp1_hit),
        "tp2_hit": int(s.tp2_hit),
        "tp3_hit": int(s.tp3_hit),
        "hl_order_id_entry": s.hl_order_id_entry,
        "hl_order_id_sl": s.hl_order_id_sl,
        "hl_order_id_tp1": s.hl_order_id_tp1,
        "hl_order_id_tp2": s.hl_order_id_tp2,
        "hl_order_id_tp3": s.hl_order_id_tp3,
        "realized_pnl": s.realized_pnl,
        "armed_at": fmt(s.armed_at),
        "triggered_at": fmt(s.triggered_at),
        "filled_at": fmt(s.filled_at),
        "closed_at": fmt(s.closed_at),
        "paper_mode": int(s.paper_mode),
        "error_message": s.error_message,
        "meta": json.dumps(s.meta) if s.meta else None,
    }


# ---------------------------------------------------------------------------
# Setup CRUD
# ---------------------------------------------------------------------------

_UPSERT_SETUP = """
INSERT INTO setups VALUES (
    :id, :created_at, :updated_at, :symbol, :side, :liquidity_level, :dollar_risk,
    :state, :wick_extreme, :validity_candle, :entry_price_actual, :stop_price,
    :position_size, :tp1_price, :tp2_price, :tp3_price,
    :tp1_size, :tp2_size, :tp3_size,
    :tp1_hit, :tp2_hit, :tp3_hit,
    :hl_order_id_entry, :hl_order_id_sl,
    :hl_order_id_tp1, :hl_order_id_tp2, :hl_order_id_tp3,
    :realized_pnl, :armed_at, :triggered_at, :filled_at, :closed_at,
    :paper_mode, :error_message, :meta
)
ON CONFLICT(id) DO UPDATE SET
    updated_at=excluded.updated_at, state=excluded.state,
    wick_extreme=excluded.wick_extreme, validity_candle=excluded.validity_candle,
    entry_price_actual=excluded.entry_price_actual, stop_price=excluded.stop_price,
    position_size=excluded.position_size,
    tp1_price=excluded.tp1_price, tp2_price=excluded.tp2_price, tp3_price=excluded.tp3_price,
    tp1_size=excluded.tp1_size, tp2_size=excluded.tp2_size, tp3_size=excluded.tp3_size,
    tp1_hit=excluded.tp1_hit, tp2_hit=excluded.tp2_hit, tp3_hit=excluded.tp3_hit,
    hl_order_id_entry=excluded.hl_order_id_entry, hl_order_id_sl=excluded.hl_order_id_sl,
    hl_order_id_tp1=excluded.hl_order_id_tp1, hl_order_id_tp2=excluded.hl_order_id_tp2,
    hl_order_id_tp3=excluded.hl_order_id_tp3,
    realized_pnl=excluded.realized_pnl,
    armed_at=excluded.armed_at, triggered_at=excluded.triggered_at,
    filled_at=excluded.filled_at, closed_at=excluded.closed_at,
    error_message=excluded.error_message, meta=excluded.meta
"""

_INSERT_AUDIT = """
INSERT INTO audit_log (timestamp, setup_id, event_type, from_state, to_state, payload, source)
VALUES (:timestamp, :setup_id, :event_type, :from_state, :to_state, :payload, :source)
"""


def save_setup(setup: Setup) -> None:
    conn = _get_conn()
    with _lock:
        conn.execute(_UPSERT_SETUP, _setup_to_params(setup))
        conn.commit()


def save_setup_and_audit(setup: Setup, event: AuditEvent) -> None:
    """Atomic: upsert setup row + append audit event in a single transaction."""
    conn = _get_conn()
    audit_params = {
        "timestamp": event.timestamp.isoformat(),
        "setup_id": event.setup_id,
        "event_type": event.event_type,
        "from_state": event.from_state,
        "to_state": event.to_state,
        "payload": json.dumps(event.payload) if event.payload else None,
        "source": event.source,
    }
    with _lock:
        conn.execute(_UPSERT_SETUP, _setup_to_params(setup))
        conn.execute(_INSERT_AUDIT, audit_params)
        conn.commit()


def load_setup(setup_id: str) -> Optional[Setup]:
    conn = _get_conn()
    row = conn.execute("SELECT * FROM setups WHERE id=?", (setup_id,)).fetchone()
    return _row_to_setup(row) if row else None


def load_active_setups() -> list[Setup]:
    placeholders = ",".join("?" * len(ACTIVE_STATES))
    state_values = [s.value for s in ACTIVE_STATES]
    conn = _get_conn()
    rows = conn.execute(
        f"SELECT * FROM setups WHERE state IN ({placeholders}) ORDER BY created_at",
        state_values,
    ).fetchall()
    return [_row_to_setup(r) for r in rows]


def load_all_setups(limit: int = 100, offset: int = 0) -> list[Setup]:
    conn = _get_conn()
    rows = conn.execute(
        "SELECT * FROM setups ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    return [_row_to_setup(r) for r in rows]


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

def append_audit_event(event: AuditEvent) -> None:
    conn = _get_conn()
    params = {
        "timestamp": event.timestamp.isoformat(),
        "setup_id": event.setup_id,
        "event_type": event.event_type,
        "from_state": event.from_state,
        "to_state": event.to_state,
        "payload": json.dumps(event.payload) if event.payload else None,
        "source": event.source,
    }
    with _lock:
        conn.execute(_INSERT_AUDIT, params)
        conn.commit()


def load_audit_log(setup_id: Optional[str] = None, limit: int = 200) -> list[AuditEvent]:
    conn = _get_conn()
    if setup_id:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE setup_id=? ORDER BY timestamp DESC LIMIT ?",
            (setup_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [
        AuditEvent(
            timestamp=datetime.fromisoformat(r["timestamp"]),
            setup_id=r["setup_id"],
            event_type=r["event_type"],
            from_state=r["from_state"],
            to_state=r["to_state"],
            payload=json.loads(r["payload"]) if r["payload"] else None,
            source=r["source"],
        )
        for r in rows
    ]


# ---------------------------------------------------------------------------
# System state (heartbeat)
# ---------------------------------------------------------------------------

def write_heartbeat() -> None:
    conn = _get_conn()
    with _lock:
        conn.execute(
            "INSERT OR REPLACE INTO system_state (key, value) VALUES ('last_heartbeat', ?)",
            (datetime.utcnow().isoformat(),),
        )
        conn.commit()


def read_heartbeat() -> Optional[datetime]:
    conn = _get_conn()
    row = conn.execute(
        "SELECT value FROM system_state WHERE key='last_heartbeat'"
    ).fetchone()
    return datetime.fromisoformat(row["value"]) if row else None


# ---------------------------------------------------------------------------
# Price snapshots (throttled by caller — typically 1/sec)
# ---------------------------------------------------------------------------

def save_price_snapshot(symbol: str, price: float, timestamp: datetime) -> None:
    conn = _get_conn()
    with _lock:
        conn.execute(
            "INSERT INTO audit_log (timestamp, setup_id, event_type, from_state, to_state, payload, source) "
            "VALUES (?, NULL, 'price_snapshot', NULL, NULL, ?, 'feed_manager')",
            (timestamp.isoformat(), json.dumps({"symbol": symbol, "price": price})),
        )
        conn.commit()


def load_price_history(
    symbol: str, from_ts: datetime, to_ts: datetime
) -> list[tuple[datetime, float]]:
    """Return (timestamp, price) pairs for a symbol within a time window."""
    conn = _get_conn()
    rows = conn.execute(
        "SELECT timestamp, payload FROM audit_log "
        "WHERE event_type='price_snapshot' AND payload LIKE ? "
        "AND timestamp >= ? AND timestamp <= ? "
        "ORDER BY timestamp ASC",
        (f'%"symbol": "{symbol}"%', from_ts.isoformat(), to_ts.isoformat()),
    ).fetchall()
    result = []
    for row in rows:
        try:
            data = json.loads(row["payload"])
            if data.get("symbol") == symbol:
                result.append((datetime.fromisoformat(row["timestamp"]), data["price"]))
        except Exception:
            pass
    return result


def get_latest_price(symbol: str) -> Optional[tuple[float, datetime]]:
    conn = _get_conn()
    row = conn.execute(
        "SELECT payload, timestamp FROM audit_log "
        "WHERE event_type='price_snapshot' AND payload LIKE ? "
        "ORDER BY timestamp DESC LIMIT 1",
        (f'%"symbol": "{symbol}"%',),
    ).fetchone()
    if not row:
        return None
    data = json.loads(row["payload"])
    return data["price"], datetime.fromisoformat(row["timestamp"])
