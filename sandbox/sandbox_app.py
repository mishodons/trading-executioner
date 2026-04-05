import streamlit as st
import streamlit.components.v1 as components
import json
import urllib.request
import time

st.set_page_config(layout="wide", page_title="Lightweight Charts Sandbox")

st.title("⚡ Lightweight Charts Sandbox (v5)")
st.markdown("Added **Volume Indicator** and removed the price label per your request.")

symbol = st.selectbox("Symbol", ["BTC", "ETH", "SOL", "ARB"], index=0)

# Helper for initial Python fetch
def fetch_candles_python(coin, interval="1m"):
    url = "https://api.hyperliquid.xyz/info"
    end_time = int(time.time() * 1000)
    hrs = {"1m": 24, "5m": 72, "15m": 168, "1h": 720, "1d": 2160}
    start_time = end_time - (1000 * 60 * 60 * hrs.get(interval, 24))
    
    body = {
        "type": "candleSnapshot",
        "req": {"coin": coin, "interval": interval, "startTime": start_time, "endTime": end_time}
    }
    
    try:
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as response:
            data = json.loads(response.read())
            formatted = []
            for c in data:
                formatted.append({
                    "time": c['t'] / 1000,
                    "open": float(c['o']),
                    "high": float(c['h']),
                    "low": float(c['l']),
                    "close": float(c['c']),
                    "volume": float(c['v'])
                })
            formatted.sort(key=lambda x: x['time'])
            return formatted
    except Exception as e:
        return []

initial_data = fetch_candles_python(symbol, "1m")
initial_data_json = json.dumps(initial_data)

# HTML/JS with Volume and Floating Intervals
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
    </style>
</head>
<body>
    <div class="ui-container">
        <div class="interval-bar">
            <button class="interval-btn active" onclick="changeInterval('1m')">1m</button>
            <button class="interval-btn" onclick="changeInterval('5m')">5m</button>
            <button class="interval-btn" onclick="changeInterval('15m')">15m</button>
            <button class="interval-btn" onclick="changeInterval('1h')">1h</button>
            <button class="interval-btn" onclick="changeInterval('1d')">1d</button>
        </div>
    </div>
    <div id="chart"></div>
    
    <script>
        let currentInterval = '1m';
        let initialData = {initial_data_json};
        let candleSeries = null;
        let volumeSeries = null;
        let ws = null;
        let lastCandle = initialData.length > 0 ? initialData[initialData.length - 1] : null;

        const chart = LightweightCharts.createChart(document.getElementById('chart'), {{
            layout: {{ 
                background: {{ type: 'solid', color: '#131722' }}, 
                textColor: '#d1d4dc',
                fontSize: 12,
            }},
            grid: {{ 
                vertLines: {{ color: '#1e222d' }}, 
                horzLines: {{ color: '#1e222d' }} 
            }},
            timeScale: {{ 
                borderColor: '#2a2e39', 
                timeVisible: true,
                rightOffset: 20,
            }},
            rightPriceScale: {{
                borderColor: '#2a2e39',
                scaleMargins: {{ top: 0.1, bottom: 0.25 }},
            }},
            crosshair: {{ mode: LightweightCharts.CrosshairMode.Normal }},
        }});
        
        // 1. Add Price Series
        candleSeries = chart.addCandlestickSeries({{
            upColor: '#089981', downColor: '#f23645',
            borderVisible: false, wickUpColor: '#089981', wickDownColor: '#f23645'
        }});

        // 2. Add Volume Series (at the bottom)
        volumeSeries = chart.addHistogramSeries({{
            color: '#26a69a',
            priceFormat: {{ type: 'volume' }},
            priceScaleId: '', // Set initial scale ID to bottom
        }});
        
        volumeSeries.priceScale().applyOptions({{
            scaleMargins: {{ top: 0.8, bottom: 0 }},
        }});

        // Map data to series
        function setChartData(data) {{
            candleSeries.setData(data);
            volumeSeries.setData(data.map(d => ({{
                time: d.time,
                value: d.volume,
                color: d.close >= d.open ? 'rgba(8, 153, 129, 0.5)' : 'rgba(242, 54, 69, 0.5)'
            }})));
        }}

        setChartData(initialData);

        window.addEventListener('resize', () => {{
            chart.applyOptions({{ width: window.innerWidth, height: window.innerHeight }});
        }});

        async function changeInterval(newInterval) {{
            if (newInterval === currentInterval) return;
            currentInterval = newInterval;
            
            document.querySelectorAll('.interval-btn').forEach(btn => {{
                btn.classList.toggle('active', btn.innerText === newInterval);
            }});
            
            try {{
                const endTime = Date.now();
                const hrsMap = {{ "1m": 24, "5m": 72, "15m": 168, "1h": 720, "1d": 2160 }};
                const startTime = endTime - (1000 * 60 * 60 * hrsMap[newInterval]);
                
                const response = await fetch('https://api.hyperliquid.xyz/info', {{
                    method: 'POST',
                    headers: {{ 'Content-Type': 'application/json' }},
                    body: JSON.stringify({{
                        type: "candleSnapshot",
                        req: {{ coin: "{symbol}", interval: newInterval, startTime: startTime, endTime: endTime }}
                    }})
                }});
                
                const data = await response.json();
                const formatted = data.map(c => ({{
                    time: c.t / 1000,
                    open: parseFloat(c.o), high: parseFloat(c.h),
                    low: parseFloat(c.l), close: parseFloat(c.c),
                    volume: parseFloat(c.v)
                }})).sort((a,b) => a.time - b.time);
                
                setChartData(formatted);
                lastCandle = formatted[formatted.length - 1];
                
            }} catch (e) {{
                console.error("Interval load error:", e);
            }}
        }}

        function startWebSocket() {{
            if (ws) ws.close();
            ws = new WebSocket('wss://api.hyperliquid.xyz/ws');
            
            ws.onopen = () => {{
                ws.send(JSON.stringify({{
                    method: "subscribe",
                    subscription: {{ type: "l2Book", coin: "{symbol}" }}
                }}));
            }};

            ws.onmessage = (event) => {{
                const msg = JSON.parse(event.data);
                if (msg.channel === 'l2Book' && msg.data && msg.data.coin === '{symbol}') {{
                    const price = parseFloat(msg.data.levels[0][0].px);
                    const now = Math.floor(Date.now() / 1000);
                    const intervalMap = {{ "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400 }};
                    const seconds = intervalMap[currentInterval];
                    const minute = Math.floor(now / seconds) * seconds;
                    
                    if (!lastCandle || minute > lastCandle.time) {{
                        lastCandle = {{ 
                            time: minute, open: price, high: price, low: price, close: price, 
                            volume: 0 // In L2 we don't have cumulative volume easily, but we can't show it here.
                        }};
                    }} else {{
                        lastCandle.close = price;
                        if (price > lastCandle.high) lastCandle.high = price;
                        if (price < lastCandle.low) lastCandle.low = price;
                    }}
                    
                    candleSeries.update(lastCandle);
                    // Volume updates are tricky with L2, so we keep volume from the last closed candle 
                    // or just don't update until the next candle snapshot.
                }}
            }};
        }}

        startWebSocket();
    </script>
</body>
</html>
"""

components.html(chart_html, height=600, scrolling=False)
st.success(f"Dashboard updated for {symbol}. Added volume indicator and removed old labels.")
