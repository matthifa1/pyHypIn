from decimal import Decimal as D
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from rich.console import Console

from events import Candle, CandleWindow, Events, Indicator, MarkPrice, Topic
from feed import DataError, Feed, History
import in_bollinger
import in_macd
import in_rsi
from main import INDICATORS, SETUP, main
from settings import Settings, load
from strategy import Dashboard


MINUTE = 60_000


def row(index, price=100, trades=1):
    start = index * MINUTE
    value = str(price)
    return dict(s="BTC", i="1m", t=start, T=start + MINUTE - 1, o="100", h="120", l="80",
                c=value, v=str(trades), n=trades)


def bars(*prices):
    return tuple(Candle(i, i, D(p), D(p), D(p), D(p), D(1), 1) for i, p in enumerate(prices))


class ConfigurationTests(unittest.TestCase):
    def test_invalid_setup_reports_the_setting(self):
        source = SETUP.read_text()
        cases = [('"BTC"', '["BTC", "ETH"]', "asset"),
                 ('"5m"', '"1m"', "duplicates"),
                 ('"4h"', '"7m"', "timeframes"),
                 ('"live"', '"sometimes"', "candle_mode"),
                 ("200", "33", "candle_count"),
                 ("200", "5000", "candle_count"),
                 ("fast = 12", "fast = 26", "fast"),
                 ("signal = 9", "signal = false", "signal"),
                 ("2.0", "nan", "deviations"),
                 ("period = 14", "period = 0", "period")]
        with TemporaryDirectory() as root:
            path = Path(root) / "setup.toml"
            for original, replacement, message in cases:
                with self.subTest(replacement=replacement):
                    path.write_text(source.replace(original, replacement))
                    with self.assertRaisesRegex(ValueError, message):
                        load(path, INDICATORS)


class IndicatorTests(unittest.TestCase):
    def test_bollinger_uses_last_period_and_population_deviation(self):
        bands = in_bollinger.configure({"period": 4, "deviations": 2})
        self.assertEqual(bands.calculate(bars(99, 1, 1, 3, 3)), (0, 2, 4, 200))

    def test_macd_aligns_seeds_and_signal(self):
        macd = in_macd.configure({"fast": 2, "slow": 3, "signal": 2})
        values = macd.calculate(bars(1, 2, 3, 5, 4))
        for value, expected in zip(values, (D(11) / 36, D(43) / 108, -D(10) / 108), strict=True):
            self.assertAlmostEqual(value, expected, places=22)

    def test_wilder_rsi_and_degenerate_series(self):
        rsi = in_rsi.configure({"period": 2})
        self.assertEqual(rsi.calculate(bars(1, 2, 1, 3)), (D(250) / 3,))
        self.assertEqual(rsi.calculate(bars(1, 1, 1)), (50,))
        self.assertEqual(rsi.calculate(bars(1, 2, 3)), (100,))
        self.assertEqual(rsi.calculate(bars(3, 2, 1)), (0,))


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.events = Events()
        self.windows = []
        self.events.windows.subscribe(self.windows.append)
        self.settings = Settings("BTC", ("1m", "5m"), 3, "live")
        self.history = History(self.settings, "1m", self.events)

    def test_snapshot_overlap_revisions_and_rollover(self):
        self.history.merge([row(1), row(2), row(3, 103, 4)], 3 * MINUTE)
        self.history.merge([row(3, 101, 2), row(3, 103, 4)], 3 * MINUTE)
        self.history.merge([row(3, 104, 5)], 3 * MINUTE)
        self.history.merge([row(4, 106)], 4 * MINUTE)
        self.assertEqual([w.revision for w in self.windows], [1, 2, 3])
        self.assertEqual([w.candles[-1].close for w in self.windows], [103, 104, 106])
        self.assertEqual([c.close for c in self.windows[-1].candles], [100, 104, 106])

    def test_closed_mode_advances_without_a_new_trade(self):
        history = History(Settings("BTC", ("1m",), 3, "closed"), "1m", self.events)
        history.merge([row(i) for i in range(4)], 3 * MINUTE)
        history.merge([row(3, 110, 2)], 4 * MINUTE - 1)
        self.assertEqual(len(self.windows), 1)
        history.needs_snapshot(4 * MINUTE, history.last_update)
        self.assertEqual(len(self.windows), 2)
        self.assertEqual(self.windows[-1].candles[-1].close, 110)

    def test_gaps_stale_data_and_repair(self):
        self.history.merge([row(1), row(3)], 3 * MINUTE)
        self.assertFalse(self.windows)
        self.assertIn("Missing", self.history.status)
        self.history.merge([row(2)], 3 * MINUTE)
        self.assertTrue(self.history.needs_snapshot(3 * MINUTE, self.history.last_update + 61))
        self.assertIn("Stale", self.history.status)
        self.history.merge([row(3)], 3 * MINUTE)
        self.assertEqual(len(self.windows), 2)
        for invalid in [dict(row(3), i="5m"), row(3, 150), dict(row(3), s="ETH"), row(4)]:
            with self.assertRaises(DataError):
                self.history.merge([invalid], 3 * MINUTE)

    def test_reconnect_subscribes_again_and_reloads_history(self):
        settings = Settings("BTC", ("1m",), 3, "live")
        first, second = Mock(), Mock()
        first.recv.return_value = ""
        second.recv.side_effect = KeyboardInterrupt
        answers = [{"universe": [{"name": "BTC"}]}, [row(1), row(2), row(3)],
                   [row(1), row(2), row(3, 102, 2)]]
        with patch("feed.create_connection", side_effect=[first, second]), \
                patch("feed.info", side_effect=answers), patch("feed.time.sleep"), \
                patch("feed.now_ms", return_value=3 * MINUTE), self.assertRaises(KeyboardInterrupt):
            Feed(settings, self.events).run()
        for socket in (first, second):
            subscriptions = [json.loads(call.args[0])["subscription"] for call in socket.send.call_args_list]
            self.assertEqual(subscriptions, [{"type": "activeAssetCtx", "coin": "BTC"},
                                             {"type": "candle", "coin": "BTC", "interval": "1m"}])
            socket.close.assert_called_once()
        self.assertEqual([w.candles[-1].close for w in self.windows], [100, 102])


class SubscriptionTests(unittest.TestCase):
    def test_all_callbacks_receive_event_even_when_unsubscribing(self):
        topic = Topic[int]()
        seen = []
        topic.subscribe(lambda n: remove() if n == 1 else seen.append(n))
        remove = topic.subscribe(seen.append)
        topic.publish(1)
        topic.publish(2)
        self.assertEqual(seen, [1, 2])

    def test_extra_indicator_interval_isolation_and_live_mark(self):
        settings, indicators = load(SETUP, INDICATORS)
        indicators += (Indicator("Example", ("Last",), 1, lambda candles: (candles[-1].close,)),)
        console = Console(file=StringIO(), width=140)
        dashboard = Dashboard(settings, indicators, console)
        events = Events()
        dashboard.subscribe(events)
        for indicator in indicators:
            indicator.subscribe(events)
        for frame, last in (("1m", 101), ("5m", 202)):
            events.windows.publish(CandleWindow("BTC", frame, "live", 1, bars(*range(1, 200), last)))
        events.marks.publish(MarkPrice(D("123.45"), 1000))
        self.assertEqual(dashboard.rows["1m"]["Example"].fields, (("Last", 101),))
        self.assertEqual(dashboard.rows["5m"]["Example"].fields, (("Last", 202),))
        with console.capture() as output:
            console.print(dashboard.render(140))
        for expected in ("Example", "101", "202", "Mark  123.45", "Bollinger", "MACD", "RSI"):
            self.assertIn(expected, output.get())

    def test_terminal_refresh_and_interrupt_cleanup(self):
        output = StringIO()
        console = Console(file=output, force_terminal=True, width=80, height=24, legacy_windows=False)
        dashboard = Dashboard(*load(SETUP, INDICATORS), console)

        def run(feed):
            for price in (109, 110):
                feed.events.marks.publish(MarkPrice(D(price), 1000))
                dashboard.live.refresh()
            raise KeyboardInterrupt

        with patch("main.Console", return_value=console), patch("main.Dashboard", return_value=dashboard), \
                patch.object(Feed, "run", run):
            self.assertEqual(main(), 0)
        text = output.getvalue()
        self.assertIn("109 USDC", text)
        self.assertIn("110 USDC", text)
        self.assertEqual(text.count("\x1b[?1049h"), 1)
        self.assertEqual(text.count("\x1b[?1049l"), 1)
        self.assertIn("\x1b[H", text)
