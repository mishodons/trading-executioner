from __future__ import annotations

from datetime import datetime, timedelta
from enum import Enum
from typing import Optional

from pydantic import BaseModel

from core.config import settings as global_settings
from core.models import Setup, TradeSide


class TriggerAction(str, Enum):
    NONE = "none"
    CROSSED = "crossed"
    TRIGGER = "trigger"
    EXPIRE = "expire"


class TriggerResult(BaseModel):
    action: TriggerAction
    wick_extreme: Optional[float] = None
    crossed_at: Optional[datetime] = None


def get_candle_open_time(timestamp: datetime, interval_minutes: int = 60) -> datetime:
    """Floor a timestamp to the nearest candle boundary."""
    total_minutes = timestamp.hour * 60 + timestamp.minute
    candle_start_minutes = (total_minutes // interval_minutes) * interval_minutes
    return timestamp.replace(
        hour=candle_start_minutes // 60,
        minute=candle_start_minutes % 60,
        second=0,
        microsecond=0,
    )


class TriggerDetector:
    """
    Stateful per-setup trigger detector.

    Create one instance when a setup is ARMED.
    Feed every price tick via on_price_tick().
    Destroy when the setup reaches a terminal state.

    State transitions handled here:
      ARMED → CROSSED → WAITING_FOR_REENTRY → TRIGGERED / EXPIRED
    """

    def __init__(self, setup: Setup) -> None:
        side_str = setup.side if isinstance(setup.side, str) else setup.side.value
        self.setup_id = setup.id
        self.symbol = setup.symbol
        self.side = side_str
        self.liquidity_level = setup.liquidity_level

        # Internal state
        self._watching: bool = True   # True while ARMED or WAITING_FOR_REENTRY
        self._crossed: bool = False
        self._wick_extreme: Optional[float] = None
        self._cross_candle: Optional[datetime] = None
        self._crossed_at: Optional[datetime] = None

        # Restore state if setup was already crossed (e.g. after reconcile)
        from core.models import SetupState
        state = SetupState(setup.state)
        if state in (SetupState.CROSSED, SetupState.WAITING_FOR_REENTRY):
            self._crossed = True
            self._wick_extreme = setup.wick_extreme
            self._cross_candle = setup.validity_candle

    def on_price_tick(self, price: float, timestamp: datetime) -> TriggerResult:
        if not self._watching:
            return TriggerResult(action=TriggerAction.NONE)

        if not self._crossed:
            return self._check_cross(price, timestamp)
        else:
            return self._check_reentry(price, timestamp)

    def _check_cross(self, price: float, timestamp: datetime) -> TriggerResult:
        if self.side == TradeSide.SHORT.value:
            crossed = price > self.liquidity_level
        else:
            crossed = price < self.liquidity_level

        if not crossed:
            return TriggerResult(action=TriggerAction.NONE)

        self._crossed = True
        self._wick_extreme = price
        self._cross_candle = get_candle_open_time(timestamp)
        self._crossed_at = timestamp

        # Apply bad filter: minimum overshoot check
        if (
            global_settings.bad_filter_enabled
            and global_settings.bad_filter_min_overshoot > 0
        ):
            overshoot = abs(price - self.liquidity_level)
            if overshoot < global_settings.bad_filter_min_overshoot:
                self._watching = False
                return TriggerResult(action=TriggerAction.EXPIRE)

        return TriggerResult(
            action=TriggerAction.CROSSED,
            wick_extreme=self._wick_extreme,
            crossed_at=self._crossed_at,
        )

    def _check_reentry(self, price: float, timestamp: datetime) -> TriggerResult:
        # Update wick extreme
        if self._wick_extreme is not None:
            if self.side == TradeSide.SHORT.value:
                self._wick_extreme = max(self._wick_extreme, price)
            else:
                self._wick_extreme = min(self._wick_extreme, price)

        # Check validity window expiry
        if self._cross_candle is not None:
            window_end = self._cross_candle + timedelta(
                hours=global_settings.reentry_candle_window
            )
            current_candle = get_candle_open_time(timestamp)
            if current_candle >= window_end:
                self._watching = False
                return TriggerResult(action=TriggerAction.EXPIRE, wick_extreme=self._wick_extreme)

        # Apply time-based bad filter
        if (
            global_settings.bad_filter_enabled
            and global_settings.bad_filter_max_sweep_seconds > 0
            and self._crossed_at is not None
        ):
            elapsed = (timestamp - self._crossed_at).total_seconds()
            if elapsed > global_settings.bad_filter_max_sweep_seconds:
                self._watching = False
                return TriggerResult(action=TriggerAction.EXPIRE, wick_extreme=self._wick_extreme)

        # Check reentry: single tick back through the liquidity level
        if self.side == TradeSide.SHORT.value:
            reentered = price <= self.liquidity_level
        else:
            reentered = price >= self.liquidity_level

        if reentered:
            self._watching = False
            return TriggerResult(action=TriggerAction.TRIGGER, wick_extreme=self._wick_extreme)

        return TriggerResult(action=TriggerAction.NONE, wick_extreme=self._wick_extreme)
