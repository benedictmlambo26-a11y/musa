import math
from decimal import Decimal, InvalidOperation, ROUND_DOWN


def drawdown_fraction(start_equity: float, current_equity: float) -> float:
    if (
        not math.isfinite(start_equity)
        or not math.isfinite(current_equity)
        or start_equity <= 0
        or current_equity < 0
    ):
        raise ValueError("Equity values must be valid positive amounts.")
    return max(0.0, (start_equity - current_equity) / start_equity)


def volume_for_risk(
    risk_cash: float,
    loss_per_lot: float,
    min_volume: float,
    max_volume: float,
    volume_step: float,
) -> float:
    values = (risk_cash, loss_per_lot, min_volume, max_volume, volume_step)
    if (
        any(not math.isfinite(value) or value <= 0 for value in values)
        or max_volume < min_volume
    ):
        raise ValueError("Broker volume and risk inputs must be positive and consistent.")
    try:
        step = Decimal(str(volume_step))
        units = (
            Decimal(str(risk_cash))
            / Decimal(str(loss_per_lot))
            / step
        ).to_integral_value(rounding=ROUND_DOWN)
        volume = min(units * step, Decimal(str(max_volume)))
        volume = (volume / step).to_integral_value(rounding=ROUND_DOWN) * step
        minimum = Decimal(str(min_volume))
    except InvalidOperation as exc:
        raise ValueError("Broker volume and risk inputs must be finite numbers.") from exc
    if volume < minimum:
        raise ValueError("Minimum broker volume would exceed the trade risk limit.")
    return float(volume)
