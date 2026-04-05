from __future__ import annotations

from datetime import datetime, timedelta

import streamlit as st

import core.database as db
from core.config import settings


def render() -> None:
    st.header("Settings & Status")

    # ------------------------------------------------------------------ #
    # Trading mode
    # ------------------------------------------------------------------ #
    st.subheader("Trading Mode")
    if settings.paper_mode:
        st.success("PAPER MODE — No real orders will be placed.", icon="✅")
        st.info(
            "To enable live trading, set `PAPER_MODE=false` in your `.env` file "
            "and restart the app. **Only do this after extensive paper and testnet testing.**"
        )
    elif settings.hl_testnet:
        st.warning("TESTNET MODE — Orders are placed on Hyperliquid testnet.", icon="⚠️")
    else:
        st.error("LIVE TRADING MODE — Real money at risk.", icon="🔴")

    st.divider()

    # ------------------------------------------------------------------ #
    # Engine health
    # ------------------------------------------------------------------ #
    st.subheader("Engine Health")
    heartbeat = db.read_heartbeat()
    if heartbeat is None:
        st.error("Engine: No heartbeat detected — engine may not be running.")
    else:
        age = (datetime.utcnow() - heartbeat).total_seconds()
        if age < 15:
            st.success(f"Engine: Running (last heartbeat {age:.0f}s ago)")
        else:
            st.error(f"Engine: Stale heartbeat ({age:.0f}s ago) — engine may be down")

    st.divider()

    # ------------------------------------------------------------------ #
    # Current configuration (read-only)
    # ------------------------------------------------------------------ #
    st.subheader("Active Configuration")
    col1, col2 = st.columns(2)
    with col1:
        st.text(f"Max dollar risk/trade: ${settings.max_dollar_risk_per_trade:.2f}")
        st.text(f"Max open setups: {settings.max_open_setups}")
        st.text(f"Reentry candle window: {settings.reentry_candle_window} candles")
    with col2:
        st.text(f"Feed timeout: {settings.feed_timeout_seconds:.0f}s")
        st.text(f"Reconnect delay: {settings.feed_reconnect_delay_seconds:.0f}s")
        st.text(f"Database: {settings.database_path}")

    st.divider()

    # ------------------------------------------------------------------ #
    # Bad setup filters
    # ------------------------------------------------------------------ #
    st.subheader("Entry Filters")
    if not settings.bad_filter_enabled:
        st.info("Bad setup filters are disabled. Enable in `.env` with `BAD_FILTER_ENABLED=true`.")
    else:
        st.success("Bad setup filters ENABLED")
        st.text(f"Min overshoot: {settings.bad_filter_min_overshoot}")
        st.text(f"Max sweep duration: {settings.bad_filter_max_sweep_seconds}s")

    st.divider()

    # ------------------------------------------------------------------ #
    # Hyperliquid connection
    # ------------------------------------------------------------------ #
    st.subheader("Hyperliquid Connection")
    if settings.hl_wallet_address:
        st.text(f"Wallet: {settings.hl_wallet_address[:8]}...{settings.hl_wallet_address[-4:]}")
    else:
        st.warning("No wallet address configured. Set `HL_WALLET_ADDRESS` in `.env`.")

    if not settings.hl_api_key:
        st.warning("No API key configured. Set `HL_API_KEY` and `HL_API_SECRET` in `.env`.")

    st.divider()

    # ------------------------------------------------------------------ #
    # Recent system events
    # ------------------------------------------------------------------ #
    st.subheader("System Events")
    events = db.load_audit_log(setup_id=None, limit=30)
    system_events = [e for e in events if e.event_type in ("system", "price_snapshot") is False
                     or e.event_type == "system"]
    system_only = [e for e in events if e.event_type == "system"]
    for e in system_only[:10]:
        ts = e.timestamp.strftime("%H:%M:%S")
        st.text(f"[{ts}] {e.payload}")
