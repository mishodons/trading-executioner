from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

from core.config import Settings
from core.exceptions import OrderPlacementError, OrderCancellationError
from core.models import PriceUpdate, TradeSide

logger = logging.getLogger(__name__)


class HyperliquidClient:
    """
    Thin async wrapper around the Hyperliquid Python SDK.

    When settings.paper_mode is True, all order methods are delegated to
    PaperEngine — real WebSocket price data is still consumed.
    """

    def __init__(self, settings: Settings):
        self._settings = settings
        self._paper_engine: Optional[object] = None  # PaperEngine injected after init

        if not settings.paper_mode:
            self._init_live_client()

    def _init_live_client(self) -> None:
        try:
            import eth_account
            from hyperliquid.exchange import Exchange
            from hyperliquid.info import Info

            account = eth_account.Account.from_key(self._settings.hl_api_secret)
            base_url = (
                "https://api.hyperliquid-testnet.xyz"
                if self._settings.hl_testnet
                else "https://api.hyperliquid.xyz"
            )
            self._info = Info(base_url, skip_ws=True)
            self._exchange = Exchange(account, base_url)
            logger.info(
                "Hyperliquid client initialised — %s mode",
                "testnet" if self._settings.hl_testnet else "mainnet",
            )
        except ImportError as exc:
            raise ImportError(
                "hyperliquid-python-sdk and eth_account are required for live trading. "
                "Install with: pip install hyperliquid-python-sdk"
            ) from exc

    def set_paper_engine(self, engine: object) -> None:
        self._paper_engine = engine

    # ------------------------------------------------------------------
    # Market data
    # ------------------------------------------------------------------

    async def get_current_price(self, symbol: str) -> float:
        if self._settings.paper_mode:
            assert self._paper_engine is not None
            return await self._paper_engine.get_current_price(symbol)  # type: ignore[union-attr]

        loop = asyncio.get_event_loop()
        mids = await loop.run_in_executor(None, self._info.all_mids)
        price_str = mids.get(symbol)
        if price_str is None:
            raise ValueError(f"Symbol {symbol!r} not found in Hyperliquid market data")
        return float(price_str)

    # ------------------------------------------------------------------
    # Order placement
    # ------------------------------------------------------------------

    async def place_market_order(
        self,
        symbol: str,
        side: TradeSide,
        size: float,
        reduce_only: bool = False,
    ) -> dict:
        """
        Returns: {"order_id": str, "status": str, "filled_price": float}
        """
        if self._settings.paper_mode:
            assert self._paper_engine is not None
            return await self._paper_engine.place_market_order(symbol, side, size, reduce_only)  # type: ignore[union-attr]

        is_buy = side == TradeSide.LONG or side == "long"
        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(
                None,
                lambda: self._exchange.market_open(symbol, is_buy, size)
                if not reduce_only
                else self._exchange.market_close(symbol, size),
            )
            return self._parse_order_result(result)
        except Exception as exc:
            raise OrderPlacementError("market", str(exc)) from exc

    async def place_limit_order(
        self,
        symbol: str,
        side: TradeSide,
        size: float,
        price: float,
        reduce_only: bool = False,
        post_only: bool = False,
    ) -> dict:
        """
        Returns: {"order_id": str, "status": str, "filled_price": float | None}
        """
        if self._settings.paper_mode:
            assert self._paper_engine is not None
            return await self._paper_engine.place_limit_order(  # type: ignore[union-attr]
                symbol, side, size, price, reduce_only
            )

        is_buy = side == TradeSide.LONG or side == "long"
        order_type = {"limit": {"tif": "Gtc"}}
        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(
                None,
                lambda: self._exchange.order(
                    symbol, is_buy, size, price, order_type, reduce_only=reduce_only
                ),
            )
            return self._parse_order_result(result)
        except Exception as exc:
            raise OrderPlacementError("limit", str(exc)) from exc

    async def place_stop_market_order(
        self,
        symbol: str,
        side: TradeSide,
        size: float,
        trigger_price: float,
    ) -> dict:
        """
        Stop-market order: when price hits trigger_price a market order fires immediately.
        Used exclusively for stop losses.
        Returns: {"order_id": str, "status": str}
        """
        if self._settings.paper_mode:
            assert self._paper_engine is not None
            return await self._paper_engine.place_stop_market_order(  # type: ignore[union-attr]
                symbol, side, size, trigger_price
            )

        is_buy = side == TradeSide.LONG or side == "long"
        order_type = {
            "trigger": {
                "triggerPx": str(trigger_price),
                "isMarket": True,
                "tpsl": "sl",
            }
        }
        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(
                None,
                lambda: self._exchange.order(
                    symbol, is_buy, size, trigger_price, order_type, reduce_only=True
                ),
            )
            return self._parse_order_result(result)
        except Exception as exc:
            raise OrderPlacementError("stop_market", str(exc)) from exc

    async def cancel_order(self, symbol: str, order_id: str) -> bool:
        if self._settings.paper_mode:
            assert self._paper_engine is not None
            return await self._paper_engine.cancel_order(symbol, order_id)  # type: ignore[union-attr]

        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(
                None,
                lambda: self._exchange.cancel(symbol, int(order_id)),
            )
            return result.get("status") == "ok"
        except Exception as exc:
            raise OrderCancellationError(f"Cancel order {order_id}: {exc}") from exc

    # ------------------------------------------------------------------
    # Account / position queries
    # ------------------------------------------------------------------

    async def get_open_orders(self, symbol: str) -> list[dict]:
        if self._settings.paper_mode:
            assert self._paper_engine is not None
            return await self._paper_engine.get_open_orders(symbol)  # type: ignore[union-attr]

        loop = asyncio.get_event_loop()
        orders = await loop.run_in_executor(
            None,
            lambda: self._info.open_orders(self._settings.hl_wallet_address),
        )
        return [o for o in orders if o.get("coin") == symbol]

    async def get_position(self, symbol: str) -> Optional[dict]:
        if self._settings.paper_mode:
            assert self._paper_engine is not None
            return await self._paper_engine.get_position(symbol)  # type: ignore[union-attr]

        loop = asyncio.get_event_loop()
        state = await loop.run_in_executor(
            None,
            lambda: self._info.user_state(self._settings.hl_wallet_address),
        )
        for pos in state.get("assetPositions", []):
            if pos["position"]["coin"] == symbol:
                return pos["position"]
        return None

    async def get_account_state(self) -> dict:
        if self._settings.paper_mode:
            assert self._paper_engine is not None
            return await self._paper_engine.get_account_state()  # type: ignore[union-attr]

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: self._info.user_state(self._settings.hl_wallet_address),
        )

    # ------------------------------------------------------------------
    # WebSocket price feed
    # ------------------------------------------------------------------

    async def subscribe_price_feed(
        self,
        symbols: list[str],
        callback: Callable[[PriceUpdate], Awaitable[None]],
    ) -> None:
        """
        Subscribe to real-time trade prices via Hyperliquid WebSocket.

        Uses the `trades` channel (one subscription per symbol) rather than
        `allMids`. allMids is a periodic mid-price snapshot (~1-3s cadence) and
        will silently miss fast liquidity sweeps that complete between snapshots.
        The trades channel fires on every individual fill, giving tick-level
        granularity so no sweep wick is skipped.

        Calls `callback` on each price update.
        Never returns — runs until the task is cancelled.
        """
        from datetime import datetime
        import json
        import websockets  # type: ignore

        ws_url = (
            "wss://api.hyperliquid-testnet.xyz/ws"
            if self._settings.hl_testnet
            else "wss://api.hyperliquid.xyz/ws"
        )

        symbol_set = set(symbols)

        while True:
            try:
                async with websockets.connect(ws_url) as ws:
                    for sym in symbols:
                        await ws.send(json.dumps({
                            "method": "subscribe",
                            "subscription": {"type": "trades", "coin": sym},
                        }))
                    logger.info("WebSocket trades feed connected for %s", symbols)
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                            if msg.get("channel") != "trades":
                                continue
                            for trade in msg.get("data", []):
                                coin = trade.get("coin")
                                if coin not in symbol_set:
                                    continue
                                price = float(trade["px"])
                                ts_ms = trade.get("time")
                                ts = (
                                    datetime.utcfromtimestamp(ts_ms / 1000)
                                    if ts_ms
                                    else datetime.utcnow()
                                )
                                await callback(PriceUpdate(
                                    symbol=coin,
                                    price=price,
                                    timestamp=ts,
                                ))
                        except Exception:
                            logger.exception("Error processing WebSocket message")
            except Exception:
                logger.exception("WebSocket disconnected; reconnecting...")
                await asyncio.sleep(self._settings.feed_reconnect_delay_seconds)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_order_result(result: dict) -> dict:
        status = result.get("status", "unknown")
        response = result.get("response", {})
        data = response.get("data", {})
        statuses = data.get("statuses", [{}])
        first = statuses[0] if statuses else {}

        order_id = str(first.get("resting", {}).get("oid", "") or
                       first.get("filled", {}).get("oid", ""))
        filled_price = first.get("filled", {}).get("avgPx")

        return {
            "order_id": order_id,
            "status": status,
            "filled_price": float(filled_price) if filled_price else None,
            "raw": result,
        }
