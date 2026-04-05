from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Awaitable, Callable, Optional

import core.database as db
from core.models import AuditEvent, PriceUpdate
from core.config import settings

logger = logging.getLogger(__name__)


class FeedManager:
    """
    Manages the real-time WebSocket price feed.

    Reconnects with exponential backoff on disconnection.
    Detects feed timeouts and forces reconnect.
    """

    def __init__(self) -> None:
        self._last_prices: dict[str, float] = {}
        self._last_message_time: Optional[datetime] = None

    def get_last_price(self, symbol: str) -> Optional[float]:
        return self._last_prices.get(symbol)

    async def run(
        self,
        symbols: list[str],
        on_price: Callable[[PriceUpdate], Awaitable[None]],
        client,  # HyperliquidClient — avoids circular import
    ) -> None:
        """
        Subscribe to price feed. Reconnects forever on failure.
        """
        delay = settings.feed_reconnect_delay_seconds
        max_delay = 60.0

        while True:
            try:
                self._last_message_time = datetime.utcnow()

                # Start timeout watchdog alongside the feed
                feed_task = asyncio.create_task(
                    self._run_feed(symbols, on_price, client)
                )
                watchdog_task = asyncio.create_task(
                    self._watchdog(feed_task)
                )

                done, pending = await asyncio.wait(
                    [feed_task, watchdog_task],
                    return_when=asyncio.FIRST_COMPLETED,
                )

                for t in pending:
                    t.cancel()

                # Check if feed raised an exception
                for t in done:
                    if not t.cancelled() and t.exception():
                        raise t.exception()  # type: ignore[misc]

                # Feed ended without error — reconnect
                logger.warning("Feed ended; reconnecting in %.0fs", delay)
                delay = min(delay * 2, max_delay)

            except asyncio.CancelledError:
                logger.info("FeedManager cancelled")
                return
            except Exception as exc:
                logger.error("Feed error: %s — reconnecting in %.0fs", exc, delay)
                db.append_audit_event(AuditEvent(
                    event_type="system",
                    payload={"action": "feed_disconnect", "reason": str(exc)},
                    source="feed_manager",
                ))
                await asyncio.sleep(delay)
                delay = min(delay * 2, max_delay)
            else:
                # Normal exit — reset delay
                delay = settings.feed_reconnect_delay_seconds

    async def _run_feed(
        self,
        symbols: list[str],
        on_price: Callable[[PriceUpdate], Awaitable[None]],
        client,
    ) -> None:
        async def wrapped_callback(update: PriceUpdate) -> None:
            self._last_prices[update.symbol] = update.price
            self._last_message_time = update.timestamp
            await on_price(update)

        await client.subscribe_price_feed(symbols, wrapped_callback)

    async def _watchdog(self, feed_task: asyncio.Task) -> None:
        """Cancel the feed task if no message received within timeout."""
        while not feed_task.done():
            await asyncio.sleep(5)
            if self._last_message_time is None:
                continue
            elapsed = (datetime.utcnow() - self._last_message_time).total_seconds()
            if elapsed > settings.feed_timeout_seconds:
                logger.warning("Feed timeout (%.0fs since last message) — forcing reconnect", elapsed)
                db.append_audit_event(AuditEvent(
                    event_type="system",
                    payload={"action": "feed_timeout", "elapsed_seconds": elapsed},
                    source="feed_manager",
                ))
                feed_task.cancel()
                return
