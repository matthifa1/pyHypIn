"""Run the read-only pyHypIn dashboard with settings from the adjacent setup.toml."""

from pathlib import Path
import sys

from rich.console import Console

from events import Events
from feed import Feed
import in_bollinger
import in_macd
import in_rsi
from settings import load
from strategy import Dashboard


SETUP = Path(__file__).with_name("setup.toml")
INDICATORS = {
    "bollinger": in_bollinger.configure,
    "macd": in_macd.configure,
    "rsi": in_rsi.configure,
}


def main() -> int:
    try:
        settings, indicators = load(SETUP, INDICATORS)
    except (OSError, ValueError) as exc:
        print(f"{SETUP}: {exc}", file=sys.stderr)
        return 2
    console = Console()
    if not console.is_terminal or console.is_dumb_terminal:
        print("pyHypIn needs an interactive terminal for in-place updates.", file=sys.stderr)
        return 2
    events = Events()
    dashboard = Dashboard(settings, indicators, console)
    dashboard.subscribe(events)
    for indicator in indicators:
        indicator.subscribe(events)
    try:
        with dashboard.live:
            Feed(settings, events).run()
    except KeyboardInterrupt:
        return 0
    except ValueError as exc:
        print(f"pyHypIn: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
