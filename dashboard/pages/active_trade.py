from __future__ import annotations

from datetime import datetime

import streamlit as st

import core.database as db
import core.state_machine as sm
from core.config import settings
from core.exceptions import InvalidTransitionError
from core.models import EngineCommand, SetupState, TERMINAL_STATES, TradeSide
from engine.engine_runner import send_command

_STATE_COLORS = {
    "draft": "secondary",
    "armed": "blue",
    "crossed": "orange",
    "waiting_for_reentry": "orange",
    "triggered": "red",
    "pending_entry": "red",
    "filled": "violet",
    "partially_filled": "violet",
    "stop_placed": "violet",
    "take_profits_placed": "green",
    "open": "green",
    "tp1_hit": "green",
    "tp2_hit": "green",
    "tp3_hit": "green",
    "stopped": "secondary",
    "cancelled": "secondary",
    "expired": "secondary",
    "rejected": "secondary",
    "error": "red",
}


def _render_arm_form() -> None:
    """Compact arm-new-setup form for the right panel."""

    # ── Direction button aesthetics ────────────────────────────────────────
    # Anchors are placed INSIDE each column so CSS only needs a simple sibling
    # walk within one column — no cross-column nth-child or stColumns wrapper.
    st.markdown("""<style>
    /* SHORT button — idle */
    div[data-testid="stElementContainer"]:has(#short-btn-anchor) ~ div[data-testid="stElementContainer"] button {
        border: 1px solid rgba(239, 68, 68, 0.3) !important;
        background: rgba(239, 68, 68, 0.04) !important;
        color: rgb(239, 68, 68) !important;
        box-shadow: none !important;
        font-weight: 500 !important;
        transition: all .2s ease !important;
    }
    /* SHORT — selected */
    div[data-testid="stElementContainer"]:has(#short-btn-anchor) ~ div[data-testid="stElementContainer"] button[data-testid="stBaseButton-primary"] {
        background: rgb(239, 68, 68) !important;
        border-color: rgb(239, 68, 68) !important;
        color: #ffffff !important;
        box-shadow: 0 4px 6px -1px rgba(239, 68, 68, 0.2), 0 2px 4px -2px rgba(239, 68, 68, 0.1) !important;
    }
    /* SHORT — hover (selected) */
    div[data-testid="stElementContainer"]:has(#short-btn-anchor) ~ div[data-testid="stElementContainer"] button:hover {
        background: rgb(220, 38, 38) !important;
        border-color: rgb(220, 38, 38) !important;
        color: #ffffff !important;
        box-shadow: 0 6px 8px -1px rgba(239, 68, 68, 0.25) !important;
        transform: translateY(-1px) !important;
    }
    /* SHORT — click */
    div[data-testid="stElementContainer"]:has(#short-btn-anchor) ~ div[data-testid="stElementContainer"] button:active {
        background: rgb(185, 28, 28) !important;
        border-color: rgb(185, 28, 28) !important;
        box-shadow: 0 2px 3px -1px rgba(239, 68, 68, 0.3) !important;
        transform: translateY(1px) !important;
    }

    /* LONG button — idle */
    div[data-testid="stElementContainer"]:has(#long-btn-anchor) ~ div[data-testid="stElementContainer"] button {
        border: 1px solid rgba(16, 185, 129, 0.35) !important;
        background: rgba(16, 185, 129, 0.04) !important;
        color: rgb(16, 185, 129) !important;
        box-shadow: none !important;
        font-weight: 500 !important;
        transition: all .2s ease !important;
    }
    /* LONG — selected */
    div[data-testid="stElementContainer"]:has(#long-btn-anchor) ~ div[data-testid="stElementContainer"] button[data-testid="stBaseButton-primary"] {
        background: rgb(16, 185, 129) !important;
        border-color: rgb(16, 185, 129) !important;
        color: #ffffff !important;
        box-shadow: 0 4px 6px -1px rgba(16, 185, 129, 0.2), 0 2px 4px -2px rgba(16, 185, 129, 0.1) !important;
    }
    /* LONG — hover */
    div[data-testid="stElementContainer"]:has(#long-btn-anchor) ~ div[data-testid="stElementContainer"] button:hover {
        background: rgb(5, 150, 105) !important;
        border-color: rgb(5, 150, 105) !important;
        color: #ffffff !important;
        box-shadow: 0 6px 8px -1px rgba(16, 185, 129, 0.25) !important;
        transform: translateY(-1px) !important;
    }
    /* LONG — click */
    div[data-testid="stElementContainer"]:has(#long-btn-anchor) ~ div[data-testid="stElementContainer"] button:active {
        background: rgb(4, 120, 87) !important;
        border-color: rgb(4, 120, 87) !important;
        box-shadow: 0 2px 3px -1px rgba(16, 185, 129, 0.3) !important;
        transform: translateY(1px) !important;
    }
    </style>""", unsafe_allow_html=True)

    st.markdown("#### New Setup")

    # If a chart click arrived this rerun, push it directly into the widget's
    # session-state key BEFORE the widget renders.  This is more reliable than
    # the dynamic-key trick, which Streamlit can silently ignore inside forms.
    if '_chart_liq_level' in st.session_state:
        st.session_state['liq_level_input'] = st.session_state['_chart_liq_level']

    active = db.load_active_setups()
    if len(active) >= settings.max_open_setups:
        st.warning(f"Max {settings.max_open_setups} active setups reached.", icon="⚠️")
        return

    # Direction toggle — outside form so buttons don't submit.
    # Anchors are placed INSIDE each column so CSS scoping is a simple
    # sibling lookup (~ div button) rather than nth-child across columns.
    if "arm_side" not in st.session_state:
        st.session_state["arm_side"] = None
    col_s, col_l = st.columns(2)
    with col_s:
        st.markdown('<span id="short-btn-anchor" style="display:none"></span>', unsafe_allow_html=True)
        if st.button(
            "⬇ SHORT", use_container_width=True,
            type="primary" if st.session_state["arm_side"] == "short" else "secondary",
            key="btn_short",
        ):
            st.session_state["arm_side"] = "short"
            st.rerun()
    with col_l:
        st.markdown('<span id="long-btn-anchor" style="display:none"></span>', unsafe_allow_html=True)
        if st.button(
            "⬆ LONG", use_container_width=True,
            type="primary" if st.session_state["arm_side"] == "long" else "secondary",
            key="btn_long",
        ):
            st.session_state["arm_side"] = "long"
            st.rerun()

    with st.form("arm_setup_form", clear_on_submit=True):
        symbol = st.text_input("Symbol", value="BTC")
        side = st.session_state.get("arm_side")
        liquidity_level = st.number_input(
            "Liquidity Level",
            min_value=0.0, value=0.0, step=0.01, format="%.4f",
            key="liq_level_input"
        )
        dollar_risk = st.number_input(
            "Dollar Risk ($)",
            min_value=1.0,
            max_value=settings.max_dollar_risk_per_trade,
            value=5.0, step=1.0,
        )
        submitted = st.form_submit_button("⚡ ARM", type="primary", use_container_width=True)

    if submitted:
        if side is None:
            st.error("Please explicitly select a side (SHORT or LONG) before arming.")
            return
        if liquidity_level <= 0:
            st.error("Liquidity level must be > 0")
            return
        _setup = type("_S", (), {})()  # use models properly
        import core.database as _db
        from core.models import Setup as _Setup
        _setup = _Setup(
            symbol=symbol.strip().upper(),
            side=TradeSide(side),
            liquidity_level=float(liquidity_level),
            dollar_risk=float(dollar_risk),
            paper_mode=settings.paper_mode,
        )
        _db.save_setup(_setup)
        sm.transition(_setup, SetupState.ARMED, source="user")
        send_command(EngineCommand(
            command_type="arm_setup",
            payload={
                "symbol": symbol.strip().upper(),
                "side": side,
                "liquidity_level": liquidity_level,
                "dollar_risk": dollar_risk,
                "setup_id": _setup.id,
            },
        ))
        st.session_state.pop('_chart_liq_level', None)
        st.session_state.pop('liq_level_input', None)
        st.session_state['arm_side'] = None
        direction_arrow = "⬇️" if side == "short" else "⬆️"
        st.success(f"{direction_arrow} {side.upper()} {symbol.strip().upper()} armed @ {liquidity_level:,.4f}")


def _render_setup_card(setup) -> None:
    state_val = setup.state if isinstance(setup.state, str) else setup.state.value
    color = _STATE_COLORS.get(state_val, "secondary")

    col_state, col_price = st.columns([3, 2])
    with col_state:
        st.markdown(f"**State:** :{color}[`{state_val.upper()}`]")
        st.caption(f"`{setup.id[:8]}…`")
    with col_price:
        price_data = db.get_latest_price(setup.symbol)
        if price_data:
            price, ts = price_data
            delta_pct = ((price - setup.liquidity_level) / setup.liquidity_level) * 100
            st.metric(f"{setup.symbol}", f"{price:,.4f}", delta=f"{delta_pct:+.3f}% from level")
        else:
            st.metric(setup.symbol, "—")

    col1, col2, col3 = st.columns(3)
    col1.metric("Direction", setup.side.upper() if setup.side else "—")
    col2.metric("Level", f"{setup.liquidity_level:,.4f}")
    col3.metric("Risk", f"${setup.dollar_risk:.2f}")

    if setup.entry_price_actual:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Entry", f"{setup.entry_price_actual:,.4f}")
        c2.metric("Size", f"{setup.position_size}")
        c3.metric("Stop", f"{setup.stop_price:,.4f}" if setup.stop_price else "—")
        notional = (setup.position_size or 0) * (setup.entry_price_actual or 0)
        c4.metric("Notional", f"${notional:,.2f}")

        if setup.tp1_price:
            tp1, tp2, tp3 = st.columns(3)
            def _tp(hit, price, size, label):
                icon = "✅" if hit else "⏳"
                return f"{icon} **{label}** {price:,.4f}"
            tp1.markdown(_tp(setup.tp1_hit, setup.tp1_price, setup.tp1_size or 0, "TP1 3R"))
            tp2.markdown(_tp(setup.tp2_hit, setup.tp2_price or 0, setup.tp2_size or 0, "TP2 5R"))
            tp3.markdown(_tp(setup.tp3_hit, setup.tp3_price or 0, setup.tp3_size or 0, "TP3 10R"))

    with st.expander("Timestamps / Log", expanded=False):
        for label, val in [("Armed", setup.armed_at), ("Triggered", setup.triggered_at), ("Filled", setup.filled_at)]:
            if val:
                st.caption(f"{label}: {val.strftime('%Y-%m-%d %H:%M:%S UTC')}")
        events = db.load_audit_log(setup_id=setup.id, limit=10)
        for e in events:
            ts = e.timestamp.strftime("%H:%M:%S")
            if e.event_type == "state_transition":
                st.text(f"[{ts}] {e.from_state} → {e.to_state}")
            elif e.event_type == "order_placed":
                st.text(f"[{ts}] ORDER: {e.payload}")

    setup_state = SetupState(state_val)
    if setup_state not in TERMINAL_STATES:
        if st.button("Cancel", key=f"cancel_{setup.id}", type="secondary", use_container_width=True):
            try:
                sm.transition(setup, SetupState.CANCELLED,
                              payload={"reason": "manual_kill_switch"}, source="user")
            except InvalidTransitionError:
                pass
            send_command(EngineCommand(
                command_type="cancel_setup",
                payload={"setup_id": setup.id},
            ))
            st.rerun()


def render() -> None:
    # Consume any pending chart click once per rerun, before rendering widgets
    from dashboard.components.price_chart import get_last_chart_click, get_last_cancel_action, _bridge_v2
    clicked = get_last_chart_click()
    if clicked is not None:
        st.session_state['_chart_liq_level'] = clicked
    
    with st.sidebar:
        st.write("DEBUG INFO:")
        st.write(f"clicked: {clicked}")
        st.write(f"_chart_liq_level: {st.session_state.get('_chart_liq_level', 0.0)}")
        q, cq, p = _bridge_v2()
        st.write(f"Queue size: {q.qsize()}")
        st.write(f"Port: {p}")

    active = db.load_active_setups()

    # Handle cancel triggered from chart hover button
    cancel_id = get_last_cancel_action()
    if cancel_id is not None:
        setup_to_cancel = next((s for s in active if s.id == cancel_id), None)
        if setup_to_cancel:
            state_val = setup_to_cancel.state if isinstance(setup_to_cancel.state, str) else setup_to_cancel.state.value
            if SetupState(state_val) not in TERMINAL_STATES:
                try:
                    sm.transition(setup_to_cancel, SetupState.CANCELLED,
                                  payload={"reason": "manual_kill_switch"}, source="user")
                except InvalidTransitionError:
                    pass
                send_command(EngineCommand(
                    command_type="cancel_setup",
                    payload={"setup_id": cancel_id},
                ))
                st.rerun()

    # ── Symbol selector ───────────────────────────────────────────────────
    all_symbols = sorted({s.symbol for s in active}) if active else ["BTC"]
    if len(all_symbols) > 1:
        chart_symbol = st.selectbox(
            "Symbol", all_symbols, key="chart_symbol", label_visibility="collapsed"
        )
    else:
        chart_symbol = all_symbols[0]

    # ── Two-column layout: chart left (65%), controls right (35%) ─────────
    col_chart, col_right = st.columns([13, 7], gap="large")

    with col_chart:
        from dashboard.components.price_chart import render_price_chart
        render_price_chart(symbol=chart_symbol, setups=active or [])

        # Active setup cards below chart
        if active:
            st.caption(f"{len(active)} active setup(s)")
            for i, setup in enumerate(active):
                symbol = setup.symbol
                side = setup.side.upper() if setup.side else ""
                level = f"{setup.liquidity_level:,.4f}"
                with st.expander(f"{symbol} {side} @ {level}", expanded=(i == 0)):
                    _render_setup_card(setup)
        else:
            st.caption("No active setups.")

    with col_right:
        _render_arm_form()

        st.divider()

        # Engine status + mode badge
        col_mode, col_eng = st.columns(2)
        with col_mode:
            if settings.paper_mode:
                st.success("PAPER", icon="✅")
            else:
                st.error("LIVE", icon="🔴")
        with col_eng:
            heartbeat = db.read_heartbeat()
            if heartbeat:
                age = (datetime.utcnow() - heartbeat).total_seconds()
                if age < 15:
                    st.success("Engine ✓", icon="🟢")
                else:
                    st.warning(f"Stale {age:.0f}s", icon="🟡")
            else:
                st.error("Engine ✗", icon="🔴")
