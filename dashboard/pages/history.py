from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

import streamlit as st

import core.database as db
from core.models import Setup, SetupState, TERMINAL_STATES


def _compute_max_r(setup: Setup, prices: list[tuple[datetime, float]]) -> Optional[float]:
    """Peak unrealized R during the trade, computed from price snapshot history."""
    if not setup.entry_price_actual or not setup.stop_price:
        return None
    R = abs(setup.entry_price_actual - setup.stop_price)
    if R == 0:
        return None
    fill_ts = setup.filled_at or setup.armed_at
    post_fill = [p for ts, p in prices if fill_ts is None or ts >= fill_ts]
    if not post_fill:
        return None
    if setup.side == "short":
        best = min(post_fill)
        return (setup.entry_price_actual - best) / R
    else:
        best = max(post_fill)
        return (best - setup.entry_price_actual) / R


def _build_chart(setup: Setup, prices: list[tuple[datetime, float]], events: list):
    """Return a plotly figure for the trade, or None if no price data."""
    try:
        import plotly.graph_objects as go
    except ImportError:
        return None

    if not prices:
        return None

    timestamps = [ts for ts, _ in prices]
    price_vals = [p for _, p in prices]

    fig = go.Figure()

    # Price line
    fig.add_trace(go.Scatter(
        x=timestamps,
        y=price_vals,
        mode="lines",
        name="Price",
        line=dict(color="#4fc3f7", width=1.5),
        hovertemplate="%{x|%H:%M:%S}<br>%{y:,.4f}<extra></extra>",
    ))

    # Horizontal level lines
    level_lines = []
    if setup.liquidity_level:
        level_lines.append((setup.liquidity_level, "#787b86", "dash", "Level"))
    if setup.entry_price_actual:
        level_lines.append((setup.entry_price_actual, "#f6c177", "solid", "Entry"))
    if setup.stop_price:
        level_lines.append((setup.stop_price, "#f23645", "dot", "SL"))
    if setup.tp1_price:
        level_lines.append((setup.tp1_price, "#089981", "dot", "TP1"))
    if setup.tp2_price:
        level_lines.append((setup.tp2_price, "#26c6da", "dot", "TP2"))
    if setup.tp3_price:
        level_lines.append((setup.tp3_price, "#7c4dff", "dot", "TP3"))

    x0 = timestamps[0]
    x1 = timestamps[-1]
    for price, color, dash, label in level_lines:
        fig.add_shape(
            type="line", x0=x0, x1=x1, y0=price, y1=price,
            line=dict(color=color, width=1.5 if label == "Entry" else 1, dash=dash),
            layer="below",
        )
        fig.add_annotation(
            x=x1, y=price,
            text=f"  {label}  {price:,.2f}",
            showarrow=False, xanchor="left",
            font=dict(size=10, color=color, family="monospace"),
            bgcolor="#131722",
            bordercolor=color,
            borderwidth=1,
            borderpad=3,
        )

    # Event markers from state transitions
    state_marker_map = {
        "filled":              ("Entry Fill",    "#f6c177",  "star",           16),
        "tp1_hit":             ("TP1",           "#089981",  "triangle-up",    14),
        "tp2_hit":             ("TP2",           "#26c6da",  "triangle-up",    14),
        "tp3_hit":             ("TP3",           "#7c4dff",  "triangle-up",    14),
        "stopped":             ("Stopped",       "#f23645",  "x",              14),
        "cancelled":           ("Cancelled",     "#787b86",  "x",              12),
        "expired":             ("Expired",       "#787b86",  "circle-open",    10),
        "triggered":           ("Triggered",     "#ff7043",  "diamond",        12),
    }

    for e in events:
        if e.event_type != "state_transition" or not e.to_state:
            continue
        marker_info = state_marker_map.get(e.to_state)
        if not marker_info:
            continue
        label, color, symbol, msize = marker_info
        # Find nearest price to this event timestamp
        if not price_vals:
            continue
        idx = min(range(len(timestamps)), key=lambda i: abs((timestamps[i] - e.timestamp).total_seconds()))
        nearest_price = price_vals[idx]
        fig.add_trace(go.Scatter(
            x=[e.timestamp],
            y=[nearest_price],
            mode="markers+text",
            name=label,
            marker=dict(color=color, size=msize, symbol=symbol,
                        line=dict(color="white", width=1.5)),
            text=[label],
            textposition="top center",
            textfont=dict(size=10, color=color, family="Inter, sans-serif"),
            hovertemplate=f"<b>{label}</b><br>%{{x|%H:%M:%S}}<br>%{{y:,.4f}}<extra></extra>",
            showlegend=False,
        ))

    # ── Compute tight y-axis range around trade levels ────────────────────
    trade_prices = [p for p in [
        setup.entry_price_actual, setup.stop_price,
        setup.tp1_price, setup.tp2_price, setup.tp3_price,
    ] if p is not None]
    if trade_prices and price_vals:
        all_relevant = trade_prices + price_vals
        y_min = min(all_relevant)
        y_max = max(all_relevant)
        y_pad = max((y_max - y_min) * 0.15, abs(setup.entry_price_actual or 0) * 0.001)
        y_range = [y_min - y_pad, y_max + y_pad]
    else:
        y_range = None

    fig.update_layout(
        height=380,
        margin=dict(l=10, r=110, t=20, b=20),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#131722",
        font=dict(color="#d1d4dc", size=11, family="Inter, sans-serif"),
        xaxis=dict(
            gridcolor="#1e222d", showgrid=True, zeroline=False,
            tickfont=dict(color="#787b86", size=10),
            showspikes=True, spikemode="across+toaxis", spikesnap="cursor",
            spikecolor="#444950", spikethickness=1, spikedash="dot",
        ),
        yaxis=dict(
            gridcolor="#1e222d", showgrid=True, zeroline=False, side="right",
            tickfont=dict(color="#787b86", size=10), tickformat=",.2f",
            range=y_range,
            showspikes=True, spikemode="across+toaxis", spikesnap="cursor",
            spikecolor="#444950", spikethickness=1, spikedash="dot",
        ),
        legend=dict(orientation="h", yanchor="bottom", y=1.02,
                    font=dict(color="#787b86", size=10), bgcolor="rgba(0,0,0,0)"),
        hovermode="x unified",
        hoverdistance=50,
        dragmode="pan",
    )

    return fig


def _render_trade_detail(setup: Setup) -> None:
    """Expanded detail card for a single completed trade."""
    has_trade = setup.entry_price_actual and setup.stop_price

    # Load price history: 2 min before fill → 2 min after close (tight window around the trade)
    fill_anchor = setup.filled_at or setup.triggered_at or setup.armed_at or setup.created_at
    from_ts = (fill_anchor - timedelta(minutes=2)) if fill_anchor else setup.created_at
    to_ts = (setup.closed_at or datetime.utcnow()) + timedelta(minutes=2)
    prices = db.load_price_history(setup.symbol, from_ts, to_ts)
    events = db.load_audit_log(setup_id=setup.id, limit=100)

    max_r = _compute_max_r(setup, prices) if has_trade else None
    r_mult = setup.r_multiple()

    # Key metrics row
    cols = st.columns(5)
    cols[0].metric("Entry", f"{setup.entry_price_actual:,.4f}" if setup.entry_price_actual else "—")
    cols[1].metric("Stop", f"{setup.stop_price:,.4f}" if setup.stop_price else "—")
    cols[2].metric("Realized R", f"{r_mult:+.2f}R" if r_mult is not None else "—")
    cols[3].metric("Max R (peak)", f"{max_r:+.2f}R" if max_r is not None else "—",
                   help="Highest unrealized R reached at any point during the trade")
    cols[4].metric("PnL", f"${setup.realized_pnl:+.2f}" if setup.realized_pnl is not None else "—")

    # TP hits
    if setup.tp1_price:
        tp_cols = st.columns(3)
        def tp_badge(hit, price, size, label):
            icon = "✅" if hit else "⬜"
            return f"{icon} **{label}** {price:,.4f} ({size} units)"
        tp_cols[0].markdown(tp_badge(setup.tp1_hit, setup.tp1_price, setup.tp1_size or 0, "TP1 3R"))
        tp_cols[1].markdown(tp_badge(setup.tp2_hit, setup.tp2_price or 0, setup.tp2_size or 0, "TP2 5R"))
        tp_cols[2].markdown(tp_badge(setup.tp3_hit, setup.tp3_price or 0, setup.tp3_size or 0, "TP3 10R"))

    # Chart
    if prices:
        fig = _build_chart(setup, prices, events)
        if fig:
            st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
    else:
        st.caption("No price history available for this trade window.")

    # Duration
    if setup.filled_at and setup.closed_at:
        duration = setup.closed_at - setup.filled_at
        total_s = int(duration.total_seconds())
        h, m, s = total_s // 3600, (total_s % 3600) // 60, total_s % 60
        st.caption(f"Trade duration: {h}h {m}m {s}s  |  Filled: {setup.filled_at.strftime('%Y-%m-%d %H:%M:%S UTC')}  |  Closed: {setup.closed_at.strftime('%Y-%m-%d %H:%M:%S UTC')}")

    # Event timeline
    with st.expander("Event Timeline", expanded=False):
        for e in events:
            ts = e.timestamp.strftime("%H:%M:%S")
            if e.event_type == "state_transition":
                st.text(f"[{ts}] {e.from_state} → {e.to_state}  (src: {e.source})")
            else:
                st.text(f"[{ts}] {e.event_type}: {e.payload}  (src: {e.source})")


def render() -> None:
    st.header("Trade History")

    all_setups = db.load_all_setups(limit=200)
    completed = [s for s in all_setups if SetupState(s.state) in TERMINAL_STATES]

    if not completed:
        st.info("No completed trades yet.")
        return

    # ------------------------------------------------------------------ #
    # Summary metrics
    # ------------------------------------------------------------------ #
    winners = [s for s in completed if s.realized_pnl and s.realized_pnl > 0]
    losers  = [s for s in completed if s.realized_pnl and s.realized_pnl < 0]
    total_pnl = sum(s.realized_pnl for s in completed if s.realized_pnl)
    r_multiples = [s.r_multiple() for s in completed if s.r_multiple() is not None]
    win_rate = len(winners) / len(completed) * 100 if completed else 0
    avg_r = sum(r_multiples) / len(r_multiples) if r_multiples else 0

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Total Trades", len(completed))
    c2.metric("Winners", len(winners))
    c3.metric("Losers", len(losers))
    c4.metric("Win Rate", f"{win_rate:.1f}%")
    c5.metric("Total PnL", f"${total_pnl:+.2f}")
    st.caption(f"Avg R: {avg_r:+.2f}R")

    st.divider()

    # ------------------------------------------------------------------ #
    # Summary table
    # ------------------------------------------------------------------ #
    rows = []
    for s in completed:
        r_mult = s.r_multiple()
        rows.append({
            "Symbol":  s.symbol,
            "Side":    s.side.upper() if s.side else "—",
            "Level":   f"{s.liquidity_level:.4f}",
            "Entry":   f"{s.entry_price_actual:.4f}" if s.entry_price_actual else "—",
            "Stop":    f"{s.stop_price:.4f}" if s.stop_price else "—",
            "R":       f"{r_mult:+.2f}R" if r_mult is not None else "—",
            "PnL":     f"${s.realized_pnl:+.2f}" if s.realized_pnl is not None else "—",
            "Outcome": s.state.upper(),
            "Mode":    "PAPER" if s.paper_mode else "LIVE",
            "Closed":  s.closed_at.strftime("%m-%d %H:%M") if s.closed_at else "—",
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()

    # ------------------------------------------------------------------ #
    # Per-trade detail with chart
    # ------------------------------------------------------------------ #
    st.subheader("Trade Detail")

    selected_id = st.selectbox(
        "Select trade",
        options=[s.id for s in completed],
        format_func=lambda sid: next(
            (f"{s.symbol} {s.side.upper() if s.side else ''} @ {s.liquidity_level:.4f}  [{s.state.upper()}]  {s.closed_at.strftime('%m-%d %H:%M') if s.closed_at else ''}"
             for s in completed if s.id == sid), sid
        ),
    )

    if selected_id:
        setup = next((s for s in completed if s.id == selected_id), None)
        if setup:
            _render_trade_detail(setup)
