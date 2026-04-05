from __future__ import annotations

import math

from core.exceptions import RiskValidationError
from core.models import TradeSide, TPLevels


def compute_position_size(
    dollar_risk: float,
    entry_price: float,
    stop_price: float,
    min_size: float = 0.0,
    size_increment: float = 0.0001,
) -> float:
    """
    Calculate position size from fixed dollar risk.

    size = dollar_risk / abs(entry_price - stop_price)

    Rounds DOWN to nearest size_increment.
    Raises RiskValidationError if resulting size is below min_size.
    """
    risk_per_unit = abs(entry_price - stop_price)
    if risk_per_unit == 0:
        raise RiskValidationError("Stop price equals entry price — risk per unit is zero")

    raw_size = dollar_risk / risk_per_unit

    if size_increment > 0:
        size = math.floor(raw_size / size_increment) * size_increment
        # Round to avoid floating point artifacts
        decimals = max(0, -int(math.floor(math.log10(size_increment))))
        size = round(size, decimals)
    else:
        size = raw_size

    if min_size > 0 and size < min_size:
        raise RiskValidationError(
            f"Computed position size {size} is below exchange minimum {min_size}. "
            f"Widen your stop or increase dollar risk."
        )

    return size


def compute_tp_levels(
    side: TradeSide,
    entry_price: float,
    stop_price: float,
    position_size: float,
    size_increment: float = 0.0001,
) -> TPLevels:
    """
    Compute TP1 (3R), TP2 (5R), TP3 (10R) prices and sizes.

    Sizes: 33.3% each at TP1 and TP2; TP3 gets the remainder to avoid
    rounding gaps.

    For LONG:  TPs are above entry
    For SHORT: TPs are below entry
    """
    side_str = side if isinstance(side, str) else side.value
    R = abs(entry_price - stop_price)

    if side_str == TradeSide.LONG.value:
        tp1_price = entry_price + 3 * R
        tp2_price = entry_price + 5 * R
        tp3_price = entry_price + 10 * R
    else:
        tp1_price = entry_price - 3 * R
        tp2_price = entry_price - 5 * R
        tp3_price = entry_price - 10 * R

    # Size split: floor 33.3% for TP1 and TP2; remainder to TP3
    if size_increment > 0:
        tp1_size = math.floor(position_size * 0.333 / size_increment) * size_increment
        tp2_size = math.floor(position_size * 0.333 / size_increment) * size_increment
        decimals = max(0, -int(math.floor(math.log10(size_increment))))
        tp1_size = round(tp1_size, decimals)
        tp2_size = round(tp2_size, decimals)
        tp3_size = round(position_size - tp1_size - tp2_size, decimals)
    else:
        tp1_size = position_size * 0.333
        tp2_size = position_size * 0.333
        tp3_size = position_size - tp1_size - tp2_size

    if tp3_size <= 0:
        raise RiskValidationError(
            f"TP size allocation leaves zero or negative size at TP3 "
            f"(position_size={position_size}, increment={size_increment})"
        )

    return TPLevels(
        tp1_price=round(tp1_price, 8),
        tp2_price=round(tp2_price, 8),
        tp3_price=round(tp3_price, 8),
        tp1_size=tp1_size,
        tp2_size=tp2_size,
        tp3_size=tp3_size,
    )
