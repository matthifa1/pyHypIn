"""Wilder's relative strength index."""

from decimal import Decimal

from events import Candle, Indicator
from settings import Options, check_keys, period


def configure(options: Options) -> Indicator:
    check_keys("RSI", options, {"period"})
    n = period(options, "period")

    def calculate(candles: tuple[Candle, ...]) -> tuple[Decimal, ...]:
        changes = [b.close - a.close for a, b in zip(candles, candles[1:])]
        gain = sum(max(Decimal(0), change) for change in changes[:n]) / n
        loss = sum(max(Decimal(0), -change) for change in changes[:n]) / n
        for change in changes[n:]:
            gain = (gain * (n - 1) + max(Decimal(0), change)) / n
            loss = (loss * (n - 1) + max(Decimal(0), -change)) / n
        return (100 * gain / (gain + loss) if gain + loss else Decimal(50),)

    return Indicator("RSI", ("RSI",), n + 1, calculate)
