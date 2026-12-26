"""Public Hyperliquid snapshots and streaming market data for a single perpetual."""

from collections import deque
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
import json
import time
from urllib.request import Request, urlopen

from websocket import WebSocketException, WebSocketTimeoutException, create_connection

from events import Candle, CandleWindow, Events, FeedStatus, MarkPrice
from settings import STEPS, Settings


HOST = "api.hyperliquid.xyz"


class DataError(ValueError):
    """An invalid or stale response from the public feed."""


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def info(kind: str, **params):
    body = json.dumps({"type": kind, **params}).encode()
    request = Request(f"https://{HOST}/info", body, {"Content-Type": "application/json"})
    with urlopen(request, timeout=8) as response:
        return json.load(response)


def parse_candle(row: dict, asset: str, interval: str) -> Candle:
    try:
        if row["s"] != asset or row["i"] != interval:
            raise DataError(f"Expected {asset} {interval} candle")
        candle = Candle(row["t"], row["T"], *(Decimal(row[key]) for key in "ohlcv"), row["n"])
    except (KeyError, TypeError, InvalidOperation) as exc:
        raise DataError(f"Malformed {interval} candle") from exc
    step = STEPS[interval]
    if (not all(type(x) is int and x >= 0 for x in (candle.start, candle.end, candle.trades))
            or candle.start % step or candle.end != candle.start + step - 1
            or not all(x.is_finite() for x in (candle.open, candle.high, candle.low, candle.close, candle.volume))
            or candle.volume < 0 or not 0 < candle.low <= candle.open <= candle.high
            or not candle.low <= candle.close <= candle.high):
        raise DataError(f"Invalid {interval} candle values")
    return candle


class History:
    """Merge snapshots and ticks by open time; publish only contiguous windows."""

    def __init__(self, settings: Settings, interval: str, events: Events):
        self.settings, self.interval, self.events = settings, interval, events
        self.step = STEPS[interval]
        self.bars: dict[int, Candle] = {}
        self.previous: tuple[Candle, ...] = ()
        self.revision = 0
        self.status = "Loading"
        self.retry_at = 0.0
        self.last_update = time.monotonic()
        self.last_boundary = -1
        self.events.status.publish(FeedStatus(self.status, interval))

    def merge(self, rows: list[dict], now: int) -> None:
        boundary = now // self.step * self.step
        earliest = boundary - self.settings.candle_count * self.step
        for row in rows:
            candle = parse_candle(row, self.settings.asset, self.interval)
            if candle.start > boundary:
                raise DataError(f"Future {self.interval} candle; check system clock")
            if candle.start < earliest:
                continue
            existing = self.bars.get(candle.start)
            # A socket tick queued during the REST request may predate the snapshot.
            if existing and (candle.trades < existing.trades or candle.volume < existing.volume):
                continue
            self.bars[candle.start] = candle
        self.refresh(now)
        self.last_update = time.monotonic()

    def needs_snapshot(self, now: int, clock: float) -> bool:
        if self.bars and now // self.step * self.step != self.last_boundary:
            self.refresh(now)
            # Give the first tick of a new candle a chance to arrive before backfilling.
            self.retry_at = max(self.retry_at, clock + 2)
        if self.status == "Ready" and clock - self.last_update > 60:
            self.status = "Stale - resyncing"
            self.events.status.publish(FeedStatus(self.status, self.interval))
            self.previous = ()
        return self.status != "Ready" and clock >= self.retry_at

    def refresh(self, now: int) -> None:
        boundary = now // self.step * self.step
        count = self.settings.candle_count
        if boundary != self.last_boundary:
            self.last_boundary = boundary
            self.bars = {t: bar for t, bar in self.bars.items() if t >= boundary - count * self.step}
        last = boundary if self.settings.candle_mode == "live" else boundary - self.step
        starts = range(last - (count - 1) * self.step, last + self.step, self.step)
        window = tuple(self.bars[t] for t in starts if t in self.bars)
        status = "Ready" if len(window) == count else f"Missing data ({len(window)}/{count})"
        if status != self.status:
            self.status = status
            self.events.status.publish(FeedStatus(status, self.interval))
        if len(window) == count and window != self.previous:
            self.revision += 1
            self.previous = window
            self.events.windows.publish(CandleWindow(
                self.settings.asset, self.interval, self.settings.candle_mode, self.revision, window
            ))

    def snapshot(self, now: int) -> None:
        start = (now // self.step - self.settings.candle_count) * self.step
        rows = info("candleSnapshot", req={"coin": self.settings.asset, "interval": self.interval,
                                           "startTime": start, "endTime": now})
        if not isinstance(rows, list):
            raise DataError(f"Invalid {self.interval} snapshot")
        self.merge(rows, now_ms())
        self.retry_at = time.monotonic() + 30


class Feed:
    def __init__(self, settings: Settings, events: Events):
        self.settings, self.events = settings, events
        self.weights: deque[tuple[float, int]] = deque()

    def reserve(self, weight: int) -> bool:
        now = time.monotonic()
        while self.weights and now - self.weights[0][0] >= 60:
            self.weights.popleft()
        if sum(w for _, w in self.weights) + weight > 1200:
            return False
        self.weights.append((now, weight))
        return True

    def run(self) -> None:
        verified = False
        delay = 1
        while True:
            started = time.monotonic()
            try:
                self.events.status.publish(FeedStatus("Connecting"))
                if not verified:
                    if not self.reserve(20):
                        raise DataError("Waiting for REST request budget")
                    meta = info("meta")
                    try:
                        symbols = {a["name"] for a in meta["universe"] if not a.get("isDelisted")}
                    except (KeyError, TypeError, AttributeError) as exc:
                        raise DataError("Invalid perpetual metadata") from exc
                    if self.settings.asset not in symbols:
                        raise ValueError(f"asset: unknown active perpetual {self.settings.asset!r} (case-sensitive)")
                    verified = True
                self.stream()
            except (OSError, HTTPException, WebSocketException, DataError, json.JSONDecodeError) as exc:
                if time.monotonic() - started > 60:
                    delay = 1
                self.events.status.publish(FeedStatus(f"Stale - retry in {delay}s: {exc}"))
                time.sleep(delay)
                delay = min(30, delay * 2)

    def stream(self) -> None:
        asset = self.settings.asset
        histories = {frame: History(self.settings, frame, self.events) for frame in self.settings.timeframes}
        socket = create_connection(f"wss://{HOST}/ws", timeout=8)
        try:
            subscriptions = [{"type": "activeAssetCtx", "coin": asset}]
            subscriptions.extend({"type": "candle", "coin": asset, "interval": frame} for frame in histories)
            for subscription in subscriptions:
                socket.send(json.dumps({"method": "subscribe", "subscription": subscription}))
            socket.settimeout(0.5)
            last_ping = last_mark = time.monotonic()
            self.events.status.publish(FeedStatus("Waiting for mark"))
            while True:
                clock, now = time.monotonic(), now_ms()
                if clock - last_ping >= 30:
                    socket.send('{"method":"ping"}')
                    last_ping = clock
                if clock - last_mark > 30:
                    raise DataError("No recent mark price")
                # Interleave backfills and socket reads so the price keeps updating.
                pending = [h for h in histories.values() if h.needs_snapshot(now, clock)]
                if pending and self.reserve(21 + (self.settings.candle_count + 1) // 60):
                    pending[0].snapshot(now)
                try:
                    raw = socket.recv()
                except WebSocketTimeoutException:
                    continue
                if not raw:
                    raise DataError("Socket disconnected")
                message = json.loads(raw)
                if not isinstance(message, dict):
                    raise DataError("Invalid WebSocket message")
                channel, data = message.get("channel"), message.get("data")
                if channel == "activeAssetCtx":
                    try:
                        if data["coin"] != asset:
                            raise DataError("Unexpected mark symbol")
                        price = Decimal(data["ctx"]["markPx"])
                    except (InvalidOperation, KeyError, TypeError) as exc:
                        raise DataError("Malformed mark price") from exc
                    if not price.is_finite() or price <= 0:
                        raise DataError("Invalid mark price")
                    last_mark = time.monotonic()
                    self.events.marks.publish(MarkPrice(price, now_ms()))
                elif channel == "candle":
                    for row in data if isinstance(data, list) else [data]:
                        if not isinstance(row, dict) or row.get("i") not in histories:
                            raise DataError("Unexpected candle interval")
                        histories[row["i"]].merge([row], now_ms())
                elif channel == "error":
                    raise DataError(f"Subscription error: {data}")
        finally:
            socket.close()
