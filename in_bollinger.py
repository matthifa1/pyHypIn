"""Population-standard-deviation bands around the moving average."""

from decimal import Decimal

from events import Candle, Indicator
from settings import Options, check_keys, period


def configure(options: Options) -> Indicator:
    check_keys("Bollinger", options, {"period", "deviations"})
    n = period(options, "period")
    multiplier = options["deviations"]
    if type(multiplier) not in (int, Decimal):
        raise ValueError("deviations must be a number")
    deviations = Decimal(multiplier)
    if not deviations.is_finite() or deviations <= 0:
        raise ValueError("deviations must be finite and positive")

    def calculate(candles: tuple[Candle, ...]) -> tuple[Decimal, ...]:
        closes = [bar.close for bar in candles[-n:]]
        mean = sum(closes) / n
        variance = sum((value - mean) ** 2 for value in closes) / n
        distance = deviations * variance.sqrt()
        return mean - distance, mean, mean + distance, 200 * distance / mean

    return Indicator("Bollinger", ("Lower", "Mid", "Upper", "Width %"), n, calculate)
