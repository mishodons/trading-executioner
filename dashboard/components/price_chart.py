from __future__ import annotations

import json
import queue as _queue
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Optional

import streamlit as st
import streamlit.components.v1 as components

from core.models import Setup


# ---------------------------------------------------------------------------
# Tiny HTTP bridge so the chart iframe can hand a clicked price back to Python.
# The server runs once per process (cache_resource survives hot-reloads).
# ---------------------------------------------------------------------------

@st.cache_resource
def _bridge_v2() -> tuple[_queue.Queue, _queue.Queue, int | None]:
    """Start a one-shot HTTP server; return (click_queue, cancel_queue, port)."""
    click_q: _queue.Queue[float] = _queue.Queue()
    cancel_q: _queue.Queue[str] = _queue.Queue()

    class _Handler(BaseHTTPRequestHandler):
        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.end_headers()

        def do_GET(self):
            if self.path.startswith("/cancel/"):
                setup_id = self.path.split("/")[-1]
                cancel_q.put(setup_id)
            elif self.path.startswith("/click/"):
                try:
                    price = float(self.path.split("/")[-1])
                    click_q.put(price)
                except ValueError:
                    pass
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.end_headers()

        def log_message(self, *args):
            pass  # suppress server logs

    port = None
    for p in range(8765, 8775):
        try:
            srv = HTTPServer(("127.0.0.1", p), _Handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            port = p
            break
        except OSError:
            continue

    return click_q, cancel_q, port


def get_last_chart_click() -> float | None:
    """Return and consume the most-recent chart-clicked price, or None."""
    click_q, _, _ = _bridge_v2()
    try:
        return click_q.get_nowait()
    except _queue.Empty:
        return None


def get_last_cancel_action() -> str | None:
    """Return and consume the most-recent chart cancel setup_id, or None."""
    _, cancel_q, _ = _bridge_v2()
    try:
        return cancel_q.get_nowait()
    except _queue.Empty:
        return None

# TradingView palette
_BULL = "#089981"
_BEAR = "#f23645"

def render_price_chart(
    symbol: str,
    setups: Optional[list[Setup]] = None,
    chart_key: str = "main",
) -> None:
    # ── Interval state ────────────────────────────────────────────────────
    state_key = f"chart_interval_{chart_key}"
    if state_key not in st.session_state:
        st.session_state[state_key] = "15m"
    interval = st.session_state[state_key]

    _, __, bridge_port = _bridge_v2()
    bridge_port_js = str(bridge_port) if bridge_port is not None else "null"

    # ── Map setups to JS-readable format ─────────────────────────────────
    setup_lines = []
    if setups:
        for s in setups:
            if s.symbol.upper() == symbol.upper():
                side = s.side if isinstance(s.side, str) else s.side.value
                color = _BULL if side == "long" else _BEAR

                setup_lines.append({
                    "price": s.liquidity_level, "color": color,
                    "label": f"Level {'↑' if side == 'long' else '↓'}", "lineStyle": 2,
                    "setup_id": s.id,
                })
                if s.entry_price_actual:
                    setup_lines.append({
                        "price": s.entry_price_actual, "color": "#f6c177",
                        "label": "Entry", "lineStyle": 2, "setup_id": s.id,
                    })
                if s.stop_price:
                    setup_lines.append({
                        "price": s.stop_price, "color": _BEAR,
                        "label": "SL", "lineStyle": 2, "setup_id": s.id,
                    })
                if s.tp1_price:
                    setup_lines.append({
                        "price": s.tp1_price, "color": _BULL,
                        "label": "TP1", "lineStyle": 2, "setup_id": s.id,
                    })
                if s.tp2_price:
                    setup_lines.append({
                        "price": s.tp2_price, "color": "#26c6da",
                        "label": "TP2", "lineStyle": 2, "setup_id": s.id,
                    })
                if s.tp3_price:
                    setup_lines.append({
                        "price": s.tp3_price, "color": "#7c4dff",
                        "label": "TP3", "lineStyle": 2, "setup_id": s.id,
                    })

    setup_lines_json = json.dumps(setup_lines)

    # ── HTML/JS Component ────────────────────────────────────────────────
    # NOTE: candle data is intentionally NOT embedded here — JS fetches it on
    # load. This keeps the HTML string stable across Streamlit reruns so the
    # iframe is never recreated in the background, eliminating the blink.
    chart_html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <script src="https://unpkg.com/lightweight-charts@4.1.1/dist/lightweight-charts.standalone.production.js"></script>
    <style>
        body {{ margin: 0; padding: 0; background: #131722; color: #d1d4dc; font-family: -apple-system, system-ui, sans-serif; overflow: hidden; }}
        #chart {{ width: 100vw; height: 100vh; }}

        .ui-container {{
            position: absolute; top: 15px; left: 15px; z-index: 100;
            display: flex; align-items: center; gap: 8px;
        }}

        .interval-bar {{
            display: flex; gap: 4px; background: rgba(30, 34, 45, 0.9);
            padding: 4px; border-radius: 6px; border: 1px solid #2a2e39; width: max-content;
        }}

        .interval-btn {{
            background: transparent; color: #787b86; border: none; padding: 6px 12px;
            font-size: 13px; font-weight: 600; cursor: pointer; border-radius: 4px;
            transition: all 0.2s;
        }}

        .interval-btn:hover {{ background: #2a2e39; color: #d1d4dc; }}
        .interval-btn.active {{ background: #2962ff; color: white; }}

        .ohlc-display {{
            display: none; align-items: center; gap: 10px;
            background: rgba(30, 34, 45, 0.9); padding: 4px 10px;
            border-radius: 6px; border: 1px solid #2a2e39;
            font-size: 12px; font-weight: 500; white-space: nowrap;
        }}
        .ohlc-display span {{ display: inline-flex; align-items: center; gap: 3px; }}
        .ohlc-lbl {{ color: #787b86; }}

        #cancel-btn {{
            position: absolute;
            display: none;
            background: rgba(242, 54, 69, 0.85);
            color: white;
            border: 1px solid #f23645;
            border-radius: 4px;
            padding: 5px 16px;
            font-size: 12px;
            font-weight: 700;
            cursor: pointer;
            z-index: 200;
            transform: translateX(-50%);
            pointer-events: auto;
            white-space: nowrap;
            user-select: none;
            letter-spacing: 0.5px;
        }}
        #cancel-btn:hover {{ background: #f23645; }}
    </style>
</head>
<body>
    <div class="ui-container">
        <div class="interval-bar">
            <button class="interval-btn {'active' if interval == '1m' else ''}" onclick="changeInterval('1m')">1m</button>
            <button class="interval-btn {'active' if interval == '5m' else ''}" onclick="changeInterval('5m')">5m</button>
            <button class="interval-btn {'active' if interval == '15m' else ''}" onclick="changeInterval('15m')">15m</button>
            <button class="interval-btn {'active' if interval == '1h' else ''}" onclick="changeInterval('1h')">1h</button>
            <button class="interval-btn {'active' if interval == '1d' else ''}" onclick="changeInterval('1d')">1d</button>
        </div>
        <div id="ohlc-display" class="ohlc-display"></div>
    </div>
    <div id="chart"></div>
    <button id="cancel-btn">✕ CANCEL</button>

    <script>
        const SYMBOL = '{symbol}';
        const BRIDGE_PORT = {bridge_port_js};
        let currentInterval = '{interval}';

        // Convert a UTC Unix timestamp (seconds) to Eastern time seconds.
        // Uses the sv-SE locale trick to get an ISO-like string in the target tz.
        function toEastern(utcSeconds) {{
            const utcMs = utcSeconds * 1000;
            const d = new Date(utcMs);
            const estString = d.toLocaleString('sv-SE', {{ timeZone: 'America/New_York' }});
            const estAsUtcMs = new Date(estString + 'Z').getTime();
            return estAsUtcMs / 1000;
        }}
        let setupLinesData = {setup_lines_json};
        let candleSeries = null;
        let volumeSeries = null;
        let lastCandle = null;
        let currentPriceLines = [];

        const chart = LightweightCharts.createChart(document.getElementById('chart'), {{
            layout: {{ background: {{ type: 'solid', color: '#131722' }}, textColor: '#d1d4dc', fontSize: 12 }},
            grid: {{ vertLines: {{ color: '#1e222d' }}, horzLines: {{ color: '#1e222d' }} }},
            timeScale: {{ borderColor: '#2a2e39', timeVisible: true, rightOffset: 20 }},
            rightPriceScale: {{ borderColor: '#2a2e39', scaleMargins: {{ top: 0.1, bottom: 0.25 }} }},
            crosshair: {{ mode: LightweightCharts.CrosshairMode.Normal }},
            handleScale: {{
                mouseWheel: true,
                pinch: true,
                axisPressedMouseMove: {{ price: true, time: true }},
            }},
        }});

        candleSeries = chart.addCandlestickSeries({{
            upColor: '#089981', downColor: '#f23645',
            borderVisible: false, wickUpColor: '#089981', wickDownColor: '#f23645'
        }});

        volumeSeries = chart.addHistogramSeries({{
            color: '#26a69a',
            priceFormat: {{ type: 'volume' }},
            priceScaleId: '',
        }});

        volumeSeries.priceScale().applyOptions({{
            scaleMargins: {{ top: 0.8, bottom: 0 }},
        }});

        // ── Y-axis scroll zoom ────────────────────────────────────────────
        // When the mouse is over the right price scale (~65px wide), intercept
        // the wheel event and expand/contract the scale margins — scroll up
        // zooms in (tighter margins), scroll down zooms out (wider margins).
        const chartEl = document.getElementById('chart');
        let mouseClientX = 0;

        document.addEventListener('mousemove', (e) => {{ mouseClientX = e.clientX; }});

        chartEl.addEventListener('wheel', (e) => {{
            const rect = chartEl.getBoundingClientRect();
            const isOverPriceScale = mouseClientX >= (rect.right - 65);

            if (isOverPriceScale) {{
                e.preventDefault();
                e.stopPropagation();

                const ps = chart.priceScale('right');
                const margins = ps.options().scaleMargins || {{ top: 0.1, bottom: 0.25 }};

                // deltaY > 0 = scroll down = zoom out (grow margins)
                // deltaY < 0 = scroll up   = zoom in  (shrink margins)
                const delta = e.deltaY > 0 ? 0.03 : -0.03;
                const newTop    = Math.max(0, Math.min(0.45, margins.top    + delta));
                const newBottom = Math.max(0, Math.min(0.45, margins.bottom + delta));

                ps.applyOptions({{ scaleMargins: {{ top: newTop, bottom: newBottom }} }});
            }}
        }}, {{ passive: false }});

        // ── 2D Grab Panning (Vertical Auto-Scale Hack) ────────────────────
        let isPanningY = false;
        let lastPanY = 0;
        let forcedMinPrice = null;
        let forcedMaxPrice = null;

        chartEl.addEventListener('mousedown', (e) => {{
            if (e.button !== 0 || e.target.tagName !== 'CANVAS') return;
            const rect = chartEl.getBoundingClientRect();
            const isOverPriceScale = e.clientX >= (rect.right - 65);
            
            if (isOverPriceScale) {{
                // If interacting with the price axis natively, release manual vertical lock
                forcedMinPrice = null;
                forcedMaxPrice = null;
                candleSeries.applyOptions({{ autoscaleInfoProvider: () => null }});
                return;
            }}
            
            isPanningY = true;
            lastPanY = e.clientY;
            
            if (forcedMaxPrice === null || forcedMinPrice === null) {{
                const height = chartEl.clientHeight;
                const topPrice = candleSeries.coordinateToPrice(0);
                const bottomPrice = candleSeries.coordinateToPrice(height);
                if (topPrice !== null && bottomPrice !== null) {{
                    forcedMaxPrice = topPrice;
                    forcedMinPrice = bottomPrice;
                }}
            }}
        }});

        window.addEventListener('mousemove', (e) => {{
            if (!isPanningY || forcedMaxPrice === null || forcedMinPrice === null) return;
            const dy = e.clientY - lastPanY;
            lastPanY = e.clientY;
            
            if (Math.abs(dy) > 0) {{
                const height = chartEl.clientHeight;
                const pricePerPixel = Math.abs(forcedMaxPrice - forcedMinPrice) / height;
                const shift = dy * pricePerPixel;
                
                forcedMaxPrice += shift;
                forcedMinPrice += shift;
                
                candleSeries.applyOptions({{
                    autoscaleInfoProvider: () => ({{
                        priceRange: {{ minValue: forcedMinPrice, maxValue: forcedMaxPrice }}
                    }})
                }});
            }}
        }});

        window.addEventListener('mouseup', () => {{
            isPanningY = false;
        }});

        // Double click to reset Auto Scale
        chartEl.addEventListener('dblclick', () => {{
            forcedMinPrice = null;
            forcedMaxPrice = null;
            candleSeries.applyOptions({{ autoscaleInfoProvider: () => null }});
            try {{ chart.timeScale().fitContent(); }} catch(err) {{}}
        }});

        // ── Setup price lines ─────────────────────────────────────────────
        function updatePriceLines() {{
            currentPriceLines.forEach(l => candleSeries.removePriceLine(l));
            currentPriceLines = [];
            setupLinesData.forEach(l => {{
                currentPriceLines.push(candleSeries.createPriceLine(l));
            }});
        }}

        function setChartData(data) {{
            candleSeries.setData(data);
            volumeSeries.setData(data.map(d => ({{
                time: d.time,
                value: d.volume,
                color: d.close >= d.open ? 'rgba(8, 153, 129, 0.5)' : 'rgba(242, 54, 69, 0.5)'
            }})));
            updatePriceLines();
        }}

        // ── Data fetch (JS-side) ──────────────────────────────────────────
        async function fetchAndSetData(interval) {{
            try {{
                const endTime = Date.now();
                const hrsMap = {{ "1m": 24, "5m": 72, "15m": 168, "1h": 720, "1d": 2160 }};
                const startTime = endTime - (1000 * 60 * 60 * hrsMap[interval]);

                const response = await fetch('https://api.hyperliquid.xyz/info', {{
                    method: 'POST',
                    headers: {{ 'Content-Type': 'application/json' }},
                    body: JSON.stringify({{
                        type: "candleSnapshot",
                        req: {{ coin: SYMBOL, interval: interval, startTime: startTime, endTime: endTime }}
                    }})
                }});

                const data = await response.json();
                const formatted = data.map(c => ({{
                    time: toEastern(c.t / 1000),
                    open: parseFloat(c.o), high: parseFloat(c.h),
                    low: parseFloat(c.l),  close: parseFloat(c.c),
                    volume: parseFloat(c.v)
                }})).sort((a, b) => a.time - b.time);

                setChartData(formatted);
                lastCandle = formatted.length > 0 ? formatted[formatted.length - 1] : null;
            }} catch (e) {{
                console.error("Fetch error:", e);
            }}
        }}

        fetchAndSetData(currentInterval);

        window.addEventListener('resize', () => {{
            chart.applyOptions({{ width: window.innerWidth, height: window.innerHeight }});
        }});

        async function changeInterval(newInterval) {{
            if (newInterval === currentInterval) return;
            currentInterval = newInterval;

            document.querySelectorAll('.interval-btn').forEach(btn => {{
                btn.classList.toggle('active', btn.innerText === newInterval);
            }});

            await fetchAndSetData(newInterval);
        }}

        // ── OHLC hover display ────────────────────────────────────────────
        const ohlcEl = document.getElementById('ohlc-display');

        function fmtPrice(p) {{
            if (p >= 10000) return p.toFixed(1);
            if (p >= 1000)  return p.toFixed(2);
            if (p >= 10)    return p.toFixed(3);
            return p.toFixed(4);
        }}

        function showOhlc(bar) {{
            if (!bar) {{ ohlcEl.style.display = 'none'; return; }}
            const color = bar.close >= bar.open ? '#089981' : '#f23645';
            ohlcEl.style.display = 'inline-flex';
            ohlcEl.innerHTML =
                `<span><span class="ohlc-lbl">O</span><span style="color:${{color}}">${{fmtPrice(bar.open)}}</span></span>` +
                `<span><span class="ohlc-lbl">H</span><span style="color:${{color}}">${{fmtPrice(bar.high)}}</span></span>` +
                `<span><span class="ohlc-lbl">L</span><span style="color:${{color}}">${{fmtPrice(bar.low)}}</span></span>` +
                `<span><span class="ohlc-lbl">C</span><span style="color:${{color}}">${{fmtPrice(bar.close)}}</span></span>`;
        }}

        chart.subscribeCrosshairMove((param) => {{
            if (!param || !param.time || !param.seriesData) {{
                showOhlc(null);
                return;
            }}
            const bar = param.seriesData.get(candleSeries);
            showOhlc(bar || null);
        }});

        // ── Click-to-set liquidity level ──────────────────────────────────
        chart.subscribeClick((param) => {{
            if (!param || !param.point || !BRIDGE_PORT) return;
            const price = candleSeries.coordinateToPrice(param.point.y);
            if (!price || price <= 0) return;

            fetch('http://127.0.0.1:' + BRIDGE_PORT + '/click/' + price.toFixed(4), {{
                mode: 'no-cors',
            }}).then(() => {{
                // DOM hack to instantly auto-populate the Streamlit UI from the iframe
                try {{
                    const labels = window.parent.document.querySelectorAll("div[data-testid='stNumberInput'] label");
                    for (let label of labels) {{
                        if (label.innerText.includes('Liquidity Level')) {{
                            const inputContainer = label.parentElement;
                            const input = inputContainer.querySelector('input');
                            if (input) {{
                                const nativeInputValueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                                nativeInputValueSetter.call(input, price.toFixed(4));
                                input.dispatchEvent(new Event('input', {{ bubbles: true }}));
                                input.dispatchEvent(new Event('blur'));
                                break;
                            }}
                        }}
                    }}
                }} catch(err) {{}} 
            }}).catch(() => {{}});
        }});

        // ── Hover-to-cancel setup lines ───────────────────────────────────
        const cancelBtn = document.getElementById('cancel-btn');
        let hoveredSetupId = null;
        let isOverCancelBtn = false;

        cancelBtn.addEventListener('mouseenter', () => {{ isOverCancelBtn = true; }});
        cancelBtn.addEventListener('mouseleave', () => {{ isOverCancelBtn = false; }});
        cancelBtn.addEventListener('click', () => {{
            if (!hoveredSetupId || !BRIDGE_PORT) return;
            fetch('http://127.0.0.1:' + BRIDGE_PORT + '/cancel/' + hoveredSetupId, {{
                mode: 'no-cors',
            }}).catch(() => {{}});
            cancelBtn.style.display = 'none';
            hoveredSetupId = null;
        }});

        chartEl.addEventListener('mousemove', (e) => {{
            if (isOverCancelBtn || !candleSeries) return;
            const rect = chartEl.getBoundingClientRect();
            const y = e.clientY - rect.top;

            // Find closest setup line within 10px
            let closestLine = null;
            let closestDiff = 10;
            setupLinesData.forEach(l => {{
                if (!l.setup_id) return;
                const lineY = candleSeries.priceToCoordinate(l.price);
                if (lineY === null) return;
                const diff = Math.abs(y - lineY);
                if (diff < closestDiff) {{
                    closestDiff = diff;
                    closestLine = l;
                }}
            }});

            if (closestLine) {{
                hoveredSetupId = closestLine.setup_id;
                const lineY = candleSeries.priceToCoordinate(closestLine.price);
                cancelBtn.style.left = (window.innerWidth / 2) + 'px';
                cancelBtn.style.top = (lineY - 14) + 'px';
                cancelBtn.style.display = 'block';
            }} else {{
                hoveredSetupId = null;
                cancelBtn.style.display = 'none';
            }}
        }});

        chartEl.addEventListener('mouseleave', () => {{
            if (!isOverCancelBtn) {{
                hoveredSetupId = null;
                cancelBtn.style.display = 'none';
            }}
        }});

        // ── WebSocket live price ──────────────────────────────────────────
        const ws = new WebSocket('wss://api.hyperliquid.xyz/ws');
        ws.onopen = () => {{
            ws.send(JSON.stringify({{
                method: "subscribe",
                subscription: {{ type: "l2Book", coin: SYMBOL }}
            }}));
        }};

        ws.onmessage = (event) => {{
            const msg = JSON.parse(event.data);
            if (msg.channel === 'l2Book' && msg.data && msg.data.coin === SYMBOL) {{
                const price = parseFloat(msg.data.levels[0][0].px);
                const now = toEastern(Math.floor(Date.now() / 1000));
                const intervalMap = {{ "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400 }};
                const seconds = intervalMap[currentInterval];
                const minute = Math.floor(now / seconds) * seconds;

                if (!lastCandle || minute > lastCandle.time) {{
                    lastCandle = {{
                        time: minute, open: price, high: price, low: price, close: price,
                        volume: (lastCandle ? lastCandle.volume : 0)
                    }};
                }} else {{
                    lastCandle.close = price;
                    if (price > lastCandle.high) lastCandle.high = price;
                    if (price < lastCandle.low)  lastCandle.low  = price;
                }}
                candleSeries.update(lastCandle);
            }}
        }};
    </script>
</body>
</html>
"""
    components.html(chart_html, height=432, scrolling=False)
