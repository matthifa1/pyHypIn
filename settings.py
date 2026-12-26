"""Read the local TOML file and validate settings before connecting."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
import tomllib

from events import Indicator


STEPS = {name: minutes * 60_000 for name, minutes in {
    "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60,
    "2h": 120, "4h": 240, "8h": 480, "12h": 720, "1d": 1440,
}.items()}

Options = dict[str, object]
Factory = Callable[[Options], Indicator]


@dataclass(frozen=True)
class Settings:
    asset: str
    timeframes: tuple[str, ...]
    candle_count: int
    candle_mode: str


def check_keys(section: str, options: Options, keys: set[str]) -> None:
    if missing := keys - options.keys():
        raise ValueError(f"{section}: missing {', '.join(sorted(missing))}")
    if extra := options.keys() - keys:
        raise ValueError(f"{section}: unknown {', '.join(sorted(extra))}")


def period(options: Options, key: str) -> int:
    value = options[key]
    if type(value) is not int or value < 1:
        raise ValueError(f"{key} must be a positive integer")
    return value


def load(path: Path, registry: Mapping[str, Factory]) -> tuple[Settings, tuple[Indicator, ...]]:
    with path.open("rb") as source:
        data = tomllib.load(source, parse_float=Decimal)
    check_keys("setup", data, {"asset", "timeframes", "candle_count", "candle_mode", *registry})
    asset, frames, mode = data["asset"], data["timeframes"], data["candle_mode"]
    if not isinstance(asset, str) or not asset or asset.strip() != asset:
        raise ValueError("asset must be a single perpetual symbol, e.g. BTC")
    if not isinstance(frames, list) or not frames or not all(isinstance(f, str) and f in STEPS for f in frames):
        raise ValueError(f"timeframes must be a nonempty list from: {', '.join(STEPS)}")
    if len(set(frames)) != len(frames):
        raise ValueError("timeframes must not contain duplicates")
    if mode not in ("live", "closed"):
        raise ValueError("candle_mode must be 'live' or 'closed'")
    indicators = []
    for section, factory in registry.items():
        if not isinstance(data[section], dict):
            raise ValueError(f"[{section}] must be a settings table")
        try:
            indicators.append(factory(data[section]))
        except ValueError as exc:
            raise ValueError(f"[{section}] {exc}") from exc
    count = period(data, "candle_count")
    minimum = max(indicator.minimum for indicator in indicators)
    if not minimum <= count <= 4999:
        raise ValueError(f"candle_count must be {minimum} to 4999 for these indicator settings")
    return Settings(asset, tuple(frames), count, mode), tuple(indicators)
