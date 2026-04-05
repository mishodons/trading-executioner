from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from core.models import TradeSide

logger = logging.getLogger(__name__)

_SLIPPAGE = 0.0005  # 0.05% market order slippage


@dataclass
class PaperOrder:
    order_id: str
    symbol: str
    side: str  # "long" | "short"
    size: float
    price: float  # limit price
    reduce_only: bool


@dataclass
class PaperStopOrder:
    """Stop-market order: triggers when price crosses trigger_price, fills at market."""
    order_id: str
    symbol: str
    side: str   # "long" | "short" — side of the closing order
    size: float
    trigger_price: float  # price that activates the market fill


class PaperEngine:
    """
    Simulates exchange order execution using real price data.

    - Market orders fill immediately at last price ± slippage.
    - Limit/stop orders are tracked and filled when price crosses them.
    - All order IDs are prefixed with "PAPER-".
    - Real WebSocket prices are injected via on_price_tick().
    """

    def __init__(self) -> None:
        self._pending: dict[str, PaperOrder] = {}
        self._pending_stops: dict[str, PaperStopOrder] = {}  # stop-market orders
        self._positions: dict[str, float] = {}       # symbol → net signed size
        self._avg_entry: dict[str, float] = {}        # symbol → average entry price
        self._last_price: dict[str, float] = {}       # symbol → last known price
        self._fill_callbacks: list = []
        self._next_id = 1

    # ------------------------------------------------------------------
    # Price feed (called by engine on each tick)
    # ------------------------------------------------------------------

    def on_price_tick(self, symbol: str, price: float) -> list[dict]:
        """
        Check pending limit and stop-market orders for fills. Returns list of fill dicts.
        """
        self._last_price[symbol] = price
        fills = []

        # ── Limit orders (TPs) ───────────────────────────────────────────
        triggered_ids = []
        for oid, order in self._pending.items():
            if order.symbol != symbol:
                continue
            if self._is_limit_filled(order, price):
                triggered_ids.append(oid)
                fill = self._apply_fill(order, price)
                fills.append(fill)
                logger.debug("PAPER limit fill: %s %s %s @ %.4f", order.side, order.size, symbol, price)
        for oid in triggered_ids:
            del self._pending[oid]

        # ── Stop-market orders (SL) ──────────────────────────────────────
        triggered_stop_ids = []
        for oid, stop in self._pending_stops.items():
            if stop.symbol != symbol:
                continue
            if self._is_stop_triggered(stop, price):
                triggered_stop_ids.append(oid)
                # Fill at market price + slippage (adverse direction)
                if stop.side == "long":
                    fill_price = price * (1 + _SLIPPAGE)
                else:
                    fill_price = price * (1 - _SLIPPAGE)
                synthetic = PaperOrder(stop.order_id, stop.symbol, stop.side,
                                       stop.size, fill_price, reduce_only=True)
                fill = self._apply_fill(synthetic, fill_price)
                fills.append(fill)
                logger.info("PAPER stop-market triggered: %s %s %s trigger=%.4f fill=%.4f",
                            stop.side, stop.size, symbol, stop.trigger_price, fill_price)
        for oid in triggered_stop_ids:
            del self._pending_stops[oid]

        return fills

    # ------------------------------------------------------------------
    # HyperliquidClient-compatible interface
    # ------------------------------------------------------------------

    async def get_current_price(self, symbol: str) -> float:
        return self._last_price.get(symbol, 0.0)

    async def place_market_order(
        self,
        symbol: str,
        side: TradeSide | str,
        size: float,
        reduce_only: bool = False,
    ) -> dict:
        side_str = side if isinstance(side, str) else side.value
        last = self._last_price.get(symbol, 0.0)
        if last == 0.0:
            return {"order_id": self._new_id(), "status": "error",
                    "filled_price": None, "error": "no_price_data"}

        if side_str == "long":
            fill_price = last * (1 + _SLIPPAGE)
        else:
            fill_price = last * (1 - _SLIPPAGE)

        order_id = self._new_id()
        self._apply_fill(
            PaperOrder(order_id, symbol, side_str, size, fill_price, reduce_only),
            fill_price,
        )
        logger.info("PAPER market %s %s %s @ %.4f", side_str, size, symbol, fill_price)
        return {"order_id": order_id, "status": "ok", "filled_price": fill_price}

    async def place_limit_order(
        self,
        symbol: str,
        side: TradeSide | str,
        size: float,
        price: float,
        reduce_only: bool = False,
        post_only: bool = False,
    ) -> dict:
        side_str = side if isinstance(side, str) else side.value
        order_id = self._new_id()
        self._pending[order_id] = PaperOrder(order_id, symbol, side_str, size, price, reduce_only)
        logger.info("PAPER limit %s %s %s @ %.4f (id=%s)", side_str, size, symbol, price, order_id)
        return {"order_id": order_id, "status": "ok", "filled_price": None}

    async def place_stop_market_order(
        self,
        symbol: str,
        side: TradeSide | str,
        size: float,
        trigger_price: float,
    ) -> dict:
        """Stop-market: triggers when price hits trigger_price, fills at market."""
        side_str = side if isinstance(side, str) else side.value
        order_id = self._new_id()
        self._pending_stops[order_id] = PaperStopOrder(
            order_id, symbol, side_str, size, trigger_price
        )
        logger.info("PAPER stop-market %s %s %s trigger=%.4f (id=%s)",
                    side_str, size, symbol, trigger_price, order_id)
        return {"order_id": order_id, "status": "ok", "filled_price": None}

    async def cancel_order(self, symbol: str, order_id: str) -> bool:
        if order_id in self._pending:
            del self._pending[order_id]
            logger.info("PAPER cancelled order %s", order_id)
            return True
        if order_id in self._pending_stops:
            del self._pending_stops[order_id]
            logger.info("PAPER cancelled stop order %s", order_id)
            return True
        return False

    async def get_open_orders(self, symbol: str) -> list[dict]:
        return [
            {"oid": oid, "coin": o.symbol, "side": o.side, "sz": o.size, "limitPx": o.price}
            for oid, o in self._pending.items()
            if o.symbol == symbol
        ]

    async def get_position(self, symbol: str) -> Optional[dict]:
        size = self._positions.get(symbol, 0.0)
        if size == 0.0:
            return None
        entry = self._avg_entry.get(symbol, 0.0)
        last = self._last_price.get(symbol, entry)
        unrealized = (last - entry) * size  # positive if in profit
        return {
            "coin": symbol,
            "szi": str(size),
            "entryPx": str(entry),
            "unrealizedPnl": str(round(unrealized, 4)),
        }

    async def get_account_state(self) -> dict:
        return {"withdrawable": "100000", "paper_mode": True}

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _new_id(self) -> str:
        oid = f"PAPER-{self._next_id:06d}"
        self._next_id += 1
        return oid

    def _is_stop_triggered(self, stop: PaperStopOrder, price: float) -> bool:
        """
        Stop-market triggers on adverse price movement:
          - Buy stop (close short): price rises TO or ABOVE trigger
          - Sell stop (close long): price falls TO or BELOW trigger
        """
        if stop.side == "long":   # buy stop — closing a short
            return price >= stop.trigger_price
        else:                     # sell stop — closing a long
            return price <= stop.trigger_price

    def _is_limit_filled(self, order: PaperOrder, price: float) -> bool:
        """
        TP limit fill logic — fires on favourable price movement:
          - Long TP (sell limit): price rises TO or ABOVE limit
          - Short TP (buy limit): price drops TO or BELOW limit
        """
        if order.side == "long":
            return price >= order.price   # sell limit: price rises to TP
        else:
            return price <= order.price   # buy limit: price drops to TP

    def _apply_fill(self, order: PaperOrder, fill_price: float) -> dict:
        symbol = order.symbol
        signed = order.size if order.side == "long" else -order.size

        prev = self._positions.get(symbol, 0.0)
        prev_entry = self._avg_entry.get(symbol, 0.0)

        new_pos = prev + signed
        if abs(new_pos) < 1e-9:
            new_pos = 0.0
            self._avg_entry[symbol] = 0.0
        elif (prev == 0.0) or (prev > 0 and signed > 0) or (prev < 0 and signed < 0):
            # Adding to position — update weighted average entry
            total = abs(prev) + abs(signed)
            self._avg_entry[symbol] = (abs(prev) * prev_entry + abs(signed) * fill_price) / total
        # else: reducing position — entry stays the same

        self._positions[symbol] = new_pos
        return {
            "order_id": order.order_id,
            "symbol": symbol,
            "side": order.side,
            "size": order.size,
            "fill_price": fill_price,
            "timestamp": datetime.utcnow().isoformat(),
        }
