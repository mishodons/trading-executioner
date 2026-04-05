from __future__ import annotations

# Trading Executioner — Streamlit entry point.
# 
# Run with:
#     streamlit run app.py
# 
# The @st.cache_resource bootstrap runs ONCE per process lifetime.
# The asyncio engine runs in a background daemon thread.
# Streamlit polls SQLite every 500ms for state updates.

import time
import logging
import sys
import os

# Ensure project root is on the path when run from any directory
sys.path.insert(0, os.path.dirname(__file__))

import streamlit as st

from core.config import settings
import core.database as db
from engine.engine_runner import start_engine, is_engine_running

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)


# ---------------------------------------------------------------------------
# One-time bootstrap (survives Streamlit reruns)
# ---------------------------------------------------------------------------

@st.cache_resource
def _bootstrap():
    db.initialize_db()
    start_engine()
    return True


_bootstrap()


# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Trading Executioner",
    page_icon="favicon.png",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Live mode warning banner
if settings.is_live_mode and not settings.hl_testnet:
    st.error("⛔ LIVE TRADING MODE ACTIVE — Real money at risk. Proceed with caution.", icon="🔴")
elif settings.hl_testnet:
    st.warning("🔶 TESTNET MODE — Orders are placed on Hyperliquid testnet.", icon="⚠️")


# ---------------------------------------------------------------------------
# Sidebar navigation
# ---------------------------------------------------------------------------

with st.sidebar:
    import base64
    icon_path = os.path.join(os.path.dirname(__file__), "favicon.png")
    if os.path.exists(icon_path):
        with open(icon_path, "rb") as f:
            encoded = base64.b64encode(f.read()).decode()
        st.markdown(
            f"""
            <div style="text-align: center; margin-bottom: 20px; margin-top: 10px;">
                <img src="data:image/png;base64,{encoded}" style="width: 220px; border-radius: 24px; box-shadow: 0 6px 16px rgba(0,0,0,0.4);">
            </div>
            <h2 style="text-align: center; margin-top: 0px; margin-bottom: 25px; font-size: 1.65rem; font-weight: 700; letter-spacing: 0.5px;">Trading Executioner</h2>
            """,
            unsafe_allow_html=True
        )
    else:
        st.title("Trading Executioner")

    if settings.paper_mode:
        st.success("PAPER MODE", icon="✅")
    elif settings.hl_testnet:
        st.warning("TESTNET", icon="⚠️")
    else:
        st.error("LIVE", icon="🔴")

    st.divider()

    page = st.radio(
        "Navigate",
        ["Active Setup", "History", "Settings"],
        label_visibility="collapsed",
    )

    st.divider()

    # Auto-refresh toggle
    auto_refresh = st.toggle("Auto-refresh", value=True)


# ---------------------------------------------------------------------------
# Page routing
# ---------------------------------------------------------------------------

if page == "Active Setup":
    from dashboard.pages.active_trade import render
    render()

elif page == "History":
    from dashboard.pages.history import render
    render()

elif page == "Settings":
    from dashboard.pages.settings_page import render
    render()


# ---------------------------------------------------------------------------
# Auto-rerun (polls SQLite for engine state changes)
# ---------------------------------------------------------------------------

if auto_refresh:
    time.sleep(settings.dashboard_poll_interval_ms / 1000)
    st.rerun()
