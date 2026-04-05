from __future__ import annotations

import streamlit as st

from core.config import settings
from core.models import EngineCommand, SetupState
from engine.engine_runner import send_command
import core.database as db


def render() -> None:
    st.header("Arm New Setup")

    # Guard: max one active setup
    active = db.load_active_setups()
    if len(active) >= settings.max_open_setups:
        st.warning(
            f"Maximum active setups ({settings.max_open_setups}) reached. "
            "Cancel the existing setup before arming a new one.",
            icon="⚠️",
        )
        _show_active_summary(active[0])
        return

    with st.form("arm_setup_form", clear_on_submit=True):
        col1, col2 = st.columns(2)
        with col1:
            symbol = st.text_input("Symbol", value="BTC", help="e.g. BTC, ETH, SOL")
            liquidity_level = st.number_input(
                "Liquidity Level (price)",
                min_value=0.0,
                value=0.0,
                step=0.01,
                format="%.4f",
                help="Exact price of the liquidity level you identified on the chart",
            )
        with col2:
            side = st.selectbox("Direction", ["short", "long"])
            dollar_risk = st.number_input(
                "Dollar Risk ($)",
                min_value=1.0,
                max_value=settings.max_dollar_risk_per_trade,
                value=5.0,
                step=1.0,
                help=f"Fixed dollar risk per trade (max ${settings.max_dollar_risk_per_trade})",
            )

        # Indicative TP preview
        if liquidity_level > 0 and dollar_risk > 0:
            _show_tp_preview(side, liquidity_level, dollar_risk)

        submitted = st.form_submit_button("ARM SETUP", type="primary", use_container_width=True)

    if submitted:
        if liquidity_level <= 0:
            st.error("Liquidity level must be greater than zero.")
            return
        if dollar_risk <= 0:
            st.error("Dollar risk must be greater than zero.")
            return

        # Write the setup directly to DB so it appears immediately (queue may be stale)
        import core.database as _db
        import core.state_machine as _sm
        from core.models import Setup as _Setup, TradeSide as _TradeSide
        _setup = _Setup(
            symbol=symbol.strip().upper(),
            side=_TradeSide(side),
            liquidity_level=float(liquidity_level),
            dollar_risk=float(dollar_risk),
            paper_mode=settings.paper_mode,
        )
        _db.save_setup(_setup)
        _sm.transition(_setup, SetupState.ARMED, source="user")
        # Also send to engine to register the TriggerDetector
        send_command(EngineCommand(
            command_type="arm_setup",
            payload={
                "symbol": symbol.strip().upper(),
                "side": side,
                "liquidity_level": liquidity_level,
                "dollar_risk": dollar_risk,
                "setup_id": _setup.id,  # engine will skip DB insert if this is set
            },
        ))
        direction_arrow = "⬇️" if side == "short" else "⬆️"
        st.markdown(
            f"""
            <div style="
                background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
                border: 1px solid #00d4aa;
                border-radius: 12px;
                padding: 24px;
                text-align: center;
                margin: 12px 0;
            ">
                <div style="font-size: 2.5rem; margin-bottom: 8px;">⚡ ARMED ⚡</div>
                <div style="font-size: 1.6rem; color: #00d4aa; font-weight: bold; margin-bottom: 4px;">
                    {direction_arrow} {side.upper()} {symbol.strip().upper()}
                </div>
                <div style="font-size: 1.1rem; color: #ccc; margin-bottom: 8px;">
                    Level: <strong style="color: white;">{liquidity_level:,.4f}</strong>
                    &nbsp;|&nbsp;
                    Risk: <strong style="color: #ffd700;">${dollar_risk:.2f}</strong>
                </div>
                <div style="font-size: 0.85rem; color: #888;">
                    Engine is watching for the sweep. Waiting for price to cross the level...
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def _show_tp_preview(side: str, level: float, risk: float) -> None:
    """Show indicative TP levels using the liquidity level as a proxy for entry."""
    st.divider()
    st.caption("Indicative TP preview (assumes entry = liquidity level, stop = level ± example wick)")
    example_wick = level * 0.002  # 0.2% example wick
    if side == "short":
        stop_approx = level + example_wick
        tp1 = level - 3 * example_wick
        tp2 = level - 5 * example_wick
        tp3 = level - 10 * example_wick
    else:
        stop_approx = level - example_wick
        tp1 = level + 3 * example_wick
        tp2 = level + 5 * example_wick
        tp3 = level + 10 * example_wick

    approx_size = risk / example_wick if example_wick > 0 else 0
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Approx Stop", f"{stop_approx:.4f}")
    c2.metric("TP1 (3R)", f"{tp1:.4f}")
    c3.metric("TP2 (5R)", f"{tp2:.4f}")
    c4.metric("TP3 (10R)", f"{tp3:.4f}")
    st.caption(f"Approx size at 0.2% wick: {approx_size:.4f} units")


def _show_active_summary(setup) -> None:
    st.info(
        f"Active: **{setup.side.upper()} {setup.symbol}** "
        f"@ level {setup.liquidity_level:.4f} | "
        f"State: `{setup.state}` | Risk: ${setup.dollar_risk:.2f}"
    )
