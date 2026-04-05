from __future__ import annotations

"""
Engine runner — owns the asyncio event loop in a background daemon thread.

Architecture:
  - Streamlit runs in the main thread; it only reads SQLite.
  - The engine runs in a daemon thread; it only writes SQLite.
  - Commands flow from Streamlit → Engine via a thread-safe queue.Queue.
  - SQLite (WAL mode) is the ONLY shared state between threads.
"""

import asyncio
import logging
import queue
import threading
from datetime import datetime
from typing import Optional

import core.database as db
import core.state_machine as sm
from core.config import settings
from core.models import (
    AuditEvent,
    EngineCommand,
    Setup,
    SetupState,
    TradeSide,
)
from engine.feed_manager import FeedManager
from engine.order_manager import OrderManager
from engine.paper_engine import PaperEngine
from engine.trigger_detector import TriggerAction, TriggerDetector
from hyperliquid.client import HyperliquidClient
from hyperliquid.reconciler import reconcile

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level singletons (safe — written once before threads start)
# ---------------------------------------------------------------------------

_engine_thread: Optional[threading.Thread] = None
_command_queue: queue.Queue = queue.Queue()
_engine_running = threading.Event()
_active_symbols: set[str] = set()

# Price snapshot throttle
_last_snapshot_time: dict[str, datetime] = {}
_SNAPSHOT_INTERVAL = 1.0  # seconds


def start_engine() -> None:
    global _engine_thread
    if _engine_thread is not None and _engine_thread.is_alive():
        return
    _engine_thread = threading.Thread(
        target=_thread_main,
        name="EngineThread",
        daemon=True,
    )
    _engine_thread.start()
    logger.info("Engine thread started")


def send_command(command: EngineCommand) -> None:
    """Called from Streamlit — thread-safe."""
    _command_queue.put_nowait(command)


def is_engine_running() -> bool:
    return _engine_running.is_set()


# ---------------------------------------------------------------------------
# Thread entry point
# ---------------------------------------------------------------------------

def _thread_main() -> None:
    try:
        asyncio.run(_engine_main())
    except Exception:
        logger.exception("Engine thread crashed")
    finally:
        _engine_running.clear()


# ---------------------------------------------------------------------------
# Asyncio main
# ---------------------------------------------------------------------------

async def _engine_main() -> None:
    _engine_running.set()
    logger.info("Engine asyncio loop started (paper_mode=%s)", settings.paper_mode)

    db.initialize_db()
    db.append_audit_event(AuditEvent(
        event_type="system",
        payload={"action": "engine_start", "paper_mode": settings.paper_mode},
        source="engine",
    ))

    # Build client
    client = HyperliquidClient(settings)
    paper = None
    if settings.paper_mode:
        paper = PaperEngine()
        client.set_paper_engine(paper)

    order_mgr = OrderManager(client)
    feed_mgr = FeedManager()

    # Detectors keyed by setup_id
    detectors: dict[str, TriggerDetector] = {}

    # Reconcile before starting the feed
    try:
        report = await reconcile(client)
    except Exception as exc:
        logger.error("Reconciliation failed: %s", exc)

    # Re-create detectors for setups that survived reconciliation
    for setup in db.load_active_setups():
        state = SetupState(setup.state)
        if state in (SetupState.ARMED, SetupState.CROSSED, SetupState.WAITING_FOR_REENTRY):
            detectors[setup.id] = TriggerDetector(setup)
            _active_symbols.add(setup.symbol)

    async def on_price(update) -> None:
        await _price_dispatcher(update, detectors, order_mgr, client, paper)

    symbols = list(_active_symbols) or ["BTC"]  # subscribe to at least BTC for feed health

    await asyncio.gather(
        feed_mgr.run(symbols, on_price, client),
        _command_processor(detectors, order_mgr),
        _heartbeat_writer(),
    )


# ---------------------------------------------------------------------------
# Price dispatcher
# ---------------------------------------------------------------------------

async def _price_dispatcher(
    update,
    detectors: dict[str, TriggerDetector],
    order_mgr: OrderManager,
    client: HyperliquidClient,
    paper: Optional[PaperEngine],
) -> None:
    symbol = update.symbol
    price = update.price
    now = update.timestamp

    # Paper engine: notify of price tick (processes pending limit orders)
    if paper is not None:
        fills = paper.on_price_tick(symbol, price)
        for fill in fills:
            await _handle_paper_fill(fill, order_mgr)

    # Throttled price snapshot (once per second per symbol)
    last_snap = _last_snapshot_time.get(symbol)
    if last_snap is None or (now - last_snap).total_seconds() >= _SNAPSHOT_INTERVAL:
        try:
            db.save_price_snapshot(symbol, price, now)
            _last_snapshot_time[symbol] = now
        except Exception:
            pass  # non-critical — never crash the engine over a price snapshot

    # Run trigger detectors
    for setup_id, detector in list(detectors.items()):
        if detector.symbol != symbol:
            continue

        result = detector.on_price_tick(price, now)

        if result.action == TriggerAction.NONE:
            continue

        setup = db.load_setup(setup_id)
        if setup is None:
            detectors.pop(setup_id, None)
            continue

        if result.action == TriggerAction.CROSSED:
            updated = setup.model_copy(update={
                "wick_extreme": result.wick_extreme,
                "validity_candle": detector._cross_candle,
            })
            db.save_setup(updated)
            sm.transition(updated, SetupState.CROSSED,
                          payload={"wick_extreme": result.wick_extreme, "price": price})
            sm.transition(
                db.load_setup(setup_id),  # type: ignore[arg-type]
                SetupState.WAITING_FOR_REENTRY,
                payload={"wick_extreme": result.wick_extreme},
            )
            logger.info(
                "Setup %s CROSSED level=%.4f wick=%.4f",
                setup_id, setup.liquidity_level, result.wick_extreme or price,
            )

        elif result.action == TriggerAction.TRIGGER:
            detectors.pop(setup_id, None)
            fresh = db.load_setup(setup_id)
            if fresh is None:
                continue
            # Update wick extreme one final time
            if result.wick_extreme:
                fresh = fresh.model_copy(update={"wick_extreme": result.wick_extreme})
                db.save_setup(fresh)
            triggered = sm.transition(fresh, SetupState.TRIGGERED,
                                      payload={"price": price, "wick_extreme": result.wick_extreme})
            logger.info("Setup %s TRIGGERED @ %.4f", setup_id, price)
            asyncio.create_task(order_mgr.execute_entry(triggered))

        elif result.action == TriggerAction.EXPIRE:
            detectors.pop(setup_id, None)
            fresh = db.load_setup(setup_id)
            if fresh:
                sm.transition(fresh, SetupState.EXPIRED,
                              payload={"reason": "validity_window_closed", "price": price})
            logger.info("Setup %s EXPIRED (window closed)", setup_id)


async def _handle_paper_fill(fill: dict, order_mgr: OrderManager) -> None:
    """
    Paper engine reported a limit order fill.
    Map it to TP or SL fill handling.
    """
    order_id = fill.get("order_id", "")
    if not order_id.startswith("PAPER-"):
        return

    # Find which setup owns this order
    for setup in db.load_active_setups():
        state = SetupState(setup.state)
        if state not in (
            SetupState.OPEN, SetupState.TP1_HIT, SetupState.TP2_HIT,
            SetupState.STOP_PLACED, SetupState.TAKE_PROFITS_PLACED,
        ):
            continue

        if setup.hl_order_id_sl == order_id:
            asyncio.create_task(order_mgr.handle_stop_fill(setup))
            return

        for i, tp_field in enumerate(("hl_order_id_tp1", "hl_order_id_tp2", "hl_order_id_tp3"), 1):
            if getattr(setup, tp_field) == order_id:
                asyncio.create_task(order_mgr.handle_tp_fill(setup, i))
                return


# ---------------------------------------------------------------------------
# Command processor
# ---------------------------------------------------------------------------

async def _command_processor(
    detectors: dict[str, TriggerDetector],
    order_mgr: OrderManager,
) -> None:
    while True:
        try:
            cmd: EngineCommand = _command_queue.get_nowait()
        except queue.Empty:
            await asyncio.sleep(0.05)
            continue

        try:
            await _handle_command(cmd, detectors, order_mgr)
        except Exception:
            logger.exception("Error handling command: %s", cmd.command_type)


async def _handle_command(
    cmd: EngineCommand,
    detectors: dict[str, TriggerDetector],
    order_mgr: OrderManager,
) -> None:
    if cmd.command_type == "arm_setup":
        p = cmd.payload

        # If dashboard already wrote the setup to DB, just load it and register detector
        existing_id = p.get("setup_id")
        if existing_id:
            armed = db.load_setup(existing_id)
            if armed is None:
                logger.warning("arm_setup: setup_id %s not found in DB", existing_id)
                return
            if armed.id not in detectors:
                detectors[armed.id] = TriggerDetector(armed)
                _active_symbols.add(armed.symbol)
                logger.info("Engine registered detector for existing setup %s", armed.id)
            return

        # Enforce max_open_setups (only for engine-originated arms)
        active = db.load_active_setups()
        if len(active) >= settings.max_open_setups:
            logger.warning("Rejected arm_setup: max_open_setups (%s) reached", settings.max_open_setups)
            db.append_audit_event(AuditEvent(
                event_type="system",
                payload={"action": "arm_rejected", "reason": "max_open_setups_reached"},
                source="engine",
            ))
            return

        setup = Setup(
            symbol=p["symbol"].upper(),
            side=TradeSide(p["side"]),
            liquidity_level=float(p["liquidity_level"]),
            dollar_risk=float(p["dollar_risk"]),
            paper_mode=settings.paper_mode,
        )
        db.save_setup(setup)
        armed = sm.transition(setup, SetupState.ARMED, source="user")
        detectors[armed.id] = TriggerDetector(armed)
        _active_symbols.add(armed.symbol)
        logger.info(
            "Setup ARMED: %s %s level=%.4f risk=$%.2f",
            armed.symbol, armed.side, armed.liquidity_level, armed.dollar_risk,
        )

    elif cmd.command_type == "cancel_setup":
        setup_id = cmd.payload.get("setup_id")
        if not setup_id:
            return
        setup = db.load_setup(setup_id)
        if setup is None:
            return
        detectors.pop(setup_id, None)
        await order_mgr.cancel_all_orders(setup)
        logger.info("Setup %s cancelled by user", setup_id)

    elif cmd.command_type == "shutdown":
        logger.info("Engine shutdown requested")
        raise asyncio.CancelledError


# ---------------------------------------------------------------------------
# Heartbeat
# ---------------------------------------------------------------------------

async def _heartbeat_writer() -> None:
    while True:
        try:
            db.write_heartbeat()
        except Exception:
            pass  # never crash the engine over a heartbeat write
        await asyncio.sleep(5)
