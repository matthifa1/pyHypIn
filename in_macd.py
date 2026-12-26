"""MACD with SMA-seeded exponential averages."""

from decimal import Decimal

from events import Candle, Indicator
from settings import Options, check_keys, period


def ema(values: list[Decimal], length: int) -> list[Decimal]:
    average = sum(values[:length]) / length
    result = [average]
    for value in values[length:]:
        average += (value - average) * 2 / (length + 1)
        result.append(average)
    return result


def configure(options: Options) -> Indicator:
    check_keys("MACD", options, {"fast", "slow", "signal"})
    fast, slow, signal = (period(options, key) for key in ("fast", "slow", "signal"))
    if fast >= slow:
        raise ValueError("fast must be less than slow")

    def calculate(candles: tuple[Candle, ...]) -> tuple[Decimal, ...]:
        closes = [bar.close for bar in candles]
        # Align both series at the first candle with a slow EMA.
        short = ema(closes, fast)[slow - fast:]
        line = [a - b for a, b in zip(short, ema(closes, slow), strict=True)]
        trigger = ema(line, signal)[-1]
        return line[-1], trigger, line[-1] - trigger

    return Indicator("MACD", ("Line", "Signal", "Hist"), slow + signal - 1, calculate)
