# 2D Chart Panning (Custom Physics Implementation)

## Overview
By default, the Lightweight Charts (v4.1.1) library natively restricts 2-dimensional free panning for mouse inputs. 
- A standard mouse drag only pans the chart **horizontally** (time axis).
- Panning **vertically** natively requires holding down the `Shift` key (which concurrently locks horizontal movement).

To achieve the "TradingView Standard" behavior—where dragging the chart canvas freely pans across both X and Y axes seamlessly—we implemented a custom physics injection inside the charting component.

## How it Works

The custom physics logic is injected inside `dashboard/components/price_chart.py` directly into the rendered HTML/JS payload. It hooks into the chart's native DOM events (`mousedown`, `mousemove`, `mouseup`) and programmatically controls the library's render engine.

### 1. Intercepting the Drag (`mousedown`)
When the user clicks on the main `<canvas>`, we capture the initial `clientY` mouse coordinate. We also use the `candleSeries.coordinateToPrice()` method to freeze the exact top-of-screen and bottom-of-screen price values at the moment the drag begins. 

*Note: If the user clicks on the right-hand price scale instead of the main canvas, the custom lock is bypassed, allowing native axis-scaling to occur.*

### 2. Computing the Physics (`mousemove`)
As the user drags their mouse, we intercept the movement and continuously calculate the vertical pixel delta (`dy`):
- We measure the total chart height in pixels and divide the currently visible price range spread by height to generate a dynamic `pricePerPixel` ratio.
- The vertical pixel `dy` movement is multiplied by `pricePerPixel` to convert raw mouse drag movement into precise price units (`shift`).
- We add this calculated `shift` to both our `forcedMinPrice` and `forcedMaxPrice` state limits.

### 3. Hijacking the Render Engine (`autoscaleInfoProvider`)
To force the chart to respect our vertical pan without fighting its internal auto-scaling systems, we inject a custom `autoscaleInfoProvider` into the `candleSeries`.
- This provider safely bypasses the library's native vertical auto-scale algorithm.
- It manually locks the visible `priceRange` to our exact calculated `forcedMinPrice` and `forcedMaxPrice` frame during the drag.
- Because we do NOT explicitly block (`e.preventDefault()`) the native events, Lightweight Charts is still allowed to handle horizontal (time) panning natively under the hood. 
- **The Result:** Combining our custom vertical override with the library's native horizontal tracking creates a perfect, frictionless 2D panning environment!

### 4. Resetting the View (`dblclick`)
To emulate TradingView's classic "double-click to reset Auto Scale" feature:
- We bind a `dblclick` event listener to the chart container.
- When triggered, we instantly set the `autoscaleInfoProvider` back to `null`, completely releasing our manual lock on the Y-axis.
- We then fire `chart.timeScale().fitContent()` to snap the most recent timeline data back into center focus.

## Relevant Files
- `sandbox/dashboard/components/price_chart.py` (Search for `2D Grab Panning`)
