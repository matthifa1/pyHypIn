"""Shared event contracts. All publishers and subscribers run on the feed loop."""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Generic, TypeVar


T = TypeVar("T")


class Topic(Generic[T]):
    def __init__(self) -> None:
        self._listeners: list[Callable[[T], None]] = []

    def subscribe(self, callback: Callable[[T], None]) -> Callable[[], None]:
        self._listeners.append(callback)
        return lambda: self._listeners.remove(callback)

    def publish(self, event: T) -> None:
        for callback in tuple(self._listeners):
            callback(event)


@dataclass(frozen=True)
class Candle:
    start: int
    end: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    trades: int


@dataclass(frozen=True)
class CandleWindow:
    asset: str
    interval: str
    mode: str
    revision: int
    candles: tuple[Candle, ...]


@dataclass(frozen=True)
class MarkPrice:
    price: Decimal
    received_ms: int


@dataclass(frozen=True)
class FeedStatus:
    message: str
    interval: str | None = None


@dataclass(frozen=True)
class IndicatorReading:
    interval: str
    revision: int
    name: str
    fields: tuple[tuple[str, Decimal], ...]


class Events:
    def __init__(self) -> None:
        self.windows = Topic[CandleWindow]()
        self.marks = Topic[MarkPrice]()
        self.status = Topic[FeedStatus]()
        self.readings = Topic[IndicatorReading]()


@dataclass(frozen=True)
class Indicator:
    name: str
    labels: tuple[str, ...]
    minimum: int
    calculate: Callable[[tuple[Candle, ...]], tuple[Decimal, ...]]

    def subscribe(self, events: Events) -> Callable[[], None]:
        def update(window: CandleWindow) -> None:
            values = self.calculate(window.candles)
            fields = tuple(zip(self.labels, values, strict=True))
            events.readings.publish(IndicatorReading(window.interval, window.revision, self.name, fields))

        return events.windows.subscribe(update)
