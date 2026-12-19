from collections.abc import Sequence
from typing import Any


def _ema(values: Sequence[float], period: int) -> list[float]:
    multiplier = 2 / (period + 1)
    result = [float(values[0])]
    for value in values[1:]:
        result.append((float(value) - result[-1]) * multiplier + result[-1])
    return result


def find_signal(
    closed_rates: Sequence[Any],
    fast_period: int,
    slow_period: int,
    atr_period: int,
) -> tuple[str, float, int] | None:
    required = max(slow_period + 2, atr_period + 1)
    if len(closed_rates) < required:
        return None

    closes = [float(rate["close"]) for rate in closed_rates]
    fast = _ema(closes, fast_period)
    slow = _ema(closes, slow_period)
    if fast[-2] <= slow[-2] and fast[-1] > slow[-1]:
        direction = "buy"
    elif fast[-2] >= slow[-2] and fast[-1] < slow[-1]:
        direction = "sell"
    else:
        return None

    true_ranges: list[float] = []
    for index in range(len(closed_rates) - atr_period, len(closed_rates)):
        current = closed_rates[index]
        previous_close = closes[index - 1]
        true_ranges.append(
            max(
                float(current["high"]) - float(current["low"]),
                abs(float(current["high"]) - previous_close),
                abs(float(current["low"]) - previous_close),
            )
        )
    atr = sum(true_ranges) / atr_period
    if atr <= 0:
        return None
    return direction, atr, int(closed_rates[-1]["time"])
