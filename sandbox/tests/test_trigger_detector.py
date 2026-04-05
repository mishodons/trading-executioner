from datetime import datetime, timedelta

import pytest

from core.models import Setup, SetupState, TradeSide
from engine.trigger_detector import TriggerAction, TriggerDetector, get_candle_open_time


def make_setup(side: str = "short", level: float = 100.0) -> Setup:
    return Setup(
        symbol="BTC",
        side=TradeSide(side),
        liquidity_level=level,
        dollar_risk=50.0,
        state=SetupState.ARMED,
    )


def candle_ts(hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2024, 1, 15, hour, minute, 0)


class TestGetCandleOpenTime:
    def test_floors_to_hour(self):
        ts = datetime(2024, 1, 15, 10, 35, 22)
        assert get_candle_open_time(ts) == datetime(2024, 1, 15, 10, 0, 0)

    def test_on_candle_boundary(self):
        ts = datetime(2024, 1, 15, 11, 0, 0)
        assert get_candle_open_time(ts) == ts


class TestTriggerDetectorShort:
    def test_no_action_before_cross(self):
        d = TriggerDetector(make_setup("short", 100.0))
        result = d.on_price_tick(99.0, candle_ts(10, 5))
        assert result.action == TriggerAction.NONE

    def test_cross_detected_above_level(self):
        d = TriggerDetector(make_setup("short", 100.0))
        result = d.on_price_tick(100.5, candle_ts(10, 5))
        assert result.action == TriggerAction.CROSSED
        assert result.wick_extreme == pytest.approx(100.5)

    def test_wick_extreme_tracked_higher(self):
        d = TriggerDetector(make_setup("short", 100.0))
        d.on_price_tick(100.5, candle_ts(10, 5))  # cross
        result = d.on_price_tick(101.2, candle_ts(10, 6))  # new wick high
        assert result.wick_extreme == pytest.approx(101.2)

    def test_reentry_triggers(self):
        d = TriggerDetector(make_setup("short", 100.0))
        d.on_price_tick(100.5, candle_ts(10, 5))  # cross
        result = d.on_price_tick(99.9, candle_ts(10, 10))  # reenter below level
        assert result.action == TriggerAction.TRIGGER
        assert result.wick_extreme == pytest.approx(100.5)

    def test_expiry_after_window(self):
        d = TriggerDetector(make_setup("short", 100.0))
        d.on_price_tick(100.5, candle_ts(10, 5))  # cross at 10:05 → candle = 10:00
        # 3 hours later — outside 2-candle window (10:00 + 2h = 12:00)
        result = d.on_price_tick(100.3, candle_ts(13, 5))
        assert result.action == TriggerAction.EXPIRE

    def test_reentry_same_candle_is_valid(self):
        d = TriggerDetector(make_setup("short", 100.0))
        d.on_price_tick(100.5, candle_ts(10, 5))  # cross
        result = d.on_price_tick(99.8, candle_ts(10, 45))  # reentry, same candle
        assert result.action == TriggerAction.TRIGGER

    def test_reentry_next_candle_is_valid(self):
        d = TriggerDetector(make_setup("short", 100.0))
        d.on_price_tick(100.5, candle_ts(10, 5))  # cross at candle 10:00
        result = d.on_price_tick(99.8, candle_ts(11, 30))  # next candle 11:00 — valid
        assert result.action == TriggerAction.TRIGGER

    def test_reentry_two_candles_later_expires(self):
        d = TriggerDetector(make_setup("short", 100.0))
        d.on_price_tick(100.5, candle_ts(10, 5))  # cross → validity: 10:00–12:00
        result = d.on_price_tick(99.8, candle_ts(12, 5))  # candle 12:00 is OUTSIDE window
        assert result.action == TriggerAction.EXPIRE

    def test_no_trigger_after_expired(self):
        d = TriggerDetector(make_setup("short", 100.0))
        d.on_price_tick(100.5, candle_ts(10, 5))  # cross
        d.on_price_tick(100.3, candle_ts(13, 5))  # expire
        result = d.on_price_tick(99.0, candle_ts(13, 10))  # should be NONE now
        assert result.action == TriggerAction.NONE


class TestTriggerDetectorLong:
    def test_cross_detected_below_level(self):
        d = TriggerDetector(make_setup("long", 100.0))
        result = d.on_price_tick(99.5, candle_ts(10, 5))
        assert result.action == TriggerAction.CROSSED
        assert result.wick_extreme == pytest.approx(99.5)

    def test_wick_extreme_tracks_lower(self):
        d = TriggerDetector(make_setup("long", 100.0))
        d.on_price_tick(99.5, candle_ts(10, 5))
        result = d.on_price_tick(98.8, candle_ts(10, 6))
        assert result.wick_extreme == pytest.approx(98.8)

    def test_reentry_triggers(self):
        d = TriggerDetector(make_setup("long", 100.0))
        d.on_price_tick(99.5, candle_ts(10, 5))  # cross
        result = d.on_price_tick(100.1, candle_ts(10, 15))  # reenter above level
        assert result.action == TriggerAction.TRIGGER
