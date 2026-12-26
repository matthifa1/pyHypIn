"""Presentation-only strategy: collect each complete set of readings and redraw in place."""

from datetime import datetime, timezone
from decimal import Decimal

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.table import Table
from rich.text import Text

from events import Events, FeedStatus, Indicator, IndicatorReading, MarkPrice
from settings import Settings


def number(value: Decimal) -> str:
    if not value:
        return "0"
    places = max(0, 6 - value.adjusted())
    if places > 10:
        return f"{value:.4E}"
    text = f"{value:,.{places}f}"
    return text.rstrip("0").rstrip(".") if places else text


class Dashboard:
    def __init__(self, settings: Settings, indicators: tuple[Indicator, ...], console: Console):
        self.settings = settings
        self.indicators = indicators
        self.mark: MarkPrice | None = None
        self.connection = "Connecting"
        self.status = {frame: "Loading" for frame in settings.timeframes}
        self.rows: dict[str, dict[str, IndicatorReading]] = {}
        self.live = Live(self.render(console.width), console=console, screen=True, refresh_per_second=6)

    def subscribe(self, events: Events) -> None:
        events.status.subscribe(self.on_status)
        events.marks.subscribe(self.on_mark)
        events.readings.subscribe(self.on_reading)

    def update(self) -> None:
        self.live.update(self.render(self.live.console.width))

    def on_status(self, status: FeedStatus) -> None:
        if status.interval is None:
            self.connection = status.message
            self.mark = None
        else:
            self.status[status.interval] = status.message
            if status.message != "Ready":
                self.rows.pop(status.interval, None)
        self.update()

    def on_mark(self, mark: MarkPrice) -> None:
        self.mark = mark
        self.connection = "Connected"
        self.update()

    def on_reading(self, reading: IndicatorReading) -> None:
        row = self.rows.setdefault(reading.interval, {})
        row[reading.name] = reading
        if len(row) == len(self.indicators) and all(r.revision == reading.revision for r in row.values()):
            self.update()

    def render(self, width: int) -> Group:
        price = number(self.mark.price) if self.mark else "--"
        title = Text(f" {self.settings.asset}  ", style="bold cyan")
        title.append(f"Mark  {price} USDC", style="bold white")
        title.append(f"   {self.connection}", style="green" if self.mark else "yellow")
        stamp = datetime.fromtimestamp(self.mark.received_ms / 1000, timezone.utc) if self.mark else None
        updated = stamp.strftime("%H:%M:%S UTC") if stamp else "--"
        subtitle = Text(f" {self.settings.candle_mode.upper()} candles  |  "
                        f"{self.settings.candle_count} per interval  |  Mark updated {updated}", style="dim")
        compact = width < 120
        table = Table(expand=True, padding=(0, 1), header_style="bold cyan", border_style="bright_black",
                      box=box.MINIMAL if compact else box.ROUNDED, show_edge=not compact,
                      row_styles=["", "on grey11"])
        table.add_column("Time", no_wrap=True)
        for indicator in self.indicators:
            header = indicator.name
            if not compact and len(indicator.labels) > 1:
                header += "\n" + " / ".join(indicator.labels)
            table.add_column(header, justify="right")
        for frame in self.settings.timeframes:
            row = self.rows.get(frame, {})
            cells = []
            for indicator in self.indicators:
                if indicator.name not in row:
                    cells.append(Text("--", style="dim"))
                    continue
                fields = row[indicator.name].fields
                if compact and len(fields) > 1:
                    text = "\n".join(f"{key} {number(value)}" for key, value in fields)
                else:
                    text = " / ".join(number(value) for _, value in fields)
                cells.append(Text(text))
            table.add_row(frame, *cells)
        notes = [f"{frame}: {state}" for frame, state in self.status.items() if state != "Ready"]
        if notes:
            return Group(title, subtitle, table, Text("  ".join(notes), style="yellow"))
        return Group(title, subtitle, table)
