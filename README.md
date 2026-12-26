# pyHypIn

Read-only terminal dashboard for one Hyperliquid perpetual. The header shows the
**mark price**, not the last trade. Each row uses the exchange's **candle closes**
for its timeframe. No wallet, API key, account, trading bot or local database is used.

## Run

Use Python 3.11+ in an interactive terminal. From the project root in PowerShell,
with the existing virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\pyHypIn\requirements.txt
.\.venv\Scripts\python.exe .\pyHypIn\main.py
```

If Rich and websocket-client are already installed, skip the first command.
From this directory with the environment activated, just run `python main.py`.
There are no command-line options. Ctrl+C closes the socket and restores the
terminal. Widen the window for a single-line row per timeframe; below 120
columns, each indicator's values are stacked. Increase the height if adding rows.

## Settings

Edit [setup.toml](setup.toml) beside the script and restart. Settings do not
depend on the directory from which you launch the app.

- `asset`: one case-sensitive, active, standard Hyperliquid mainnet perpetual
  such as `BTC` or `ETH`. No spot pairs or builder-deployed markets.
- `timeframes`: distinct values in display order. Supported: `1m`, `3m`, `5m`,
  `15m`, `30m`, `1h`, `2h`, `4h`, `8h`, `12h`, `1d`.
- `candle_count`: history per timeframe. Default 200; maximum 4,999, leaving
  room for a forming candle. The minimum is the largest of the Bollinger
  period, MACD slow + signal - 1, and RSI period + 1 (34 by default).
- `candle_mode`: `live` includes the forming candle, so readings can change
  before it closes. `closed` uses only completed candles. The mark stays live
  in both modes. Keep the system clock synchronized for interval boundaries.

All indicator periods are positive integers. Bollinger shows the moving
average and bands at `deviations` population standard deviations above and
below it, plus width as a percentage of the average. MACD shows the fast
minus slow EMA, its signal EMA and their difference (histogram). Fast must be
less than slow. EMAs start with a simple average. RSI uses Wilder smoothing,
with a flat series reported as 50. Each calculation starts from the configured
window, so changing its length can affect smoothed values.

## Data flow and extensions

1. [feed.py](feed.py) subscribes to Hyperliquid's public `activeAssetCtx` and
   `candle` streams, seeds each interval with `candleSnapshot` and merges
   updates by start time. Loading, gaps, stale data and retries are displayed
   instead of fabricating candles. Interrupted connections resubscribe and
   reload history. A newly listed asset may have too little history for a row.
2. [events.py](events.py) provides typed topics. Every subscribed callback
   receives the same immutable window. Each indicator publishes labeled
   values for that window's revision. Callbacks run in order on the feed loop;
   keep them short and free of blocking I/O.
3. [strategy.py](strategy.py) renders complete sets of readings and independent
   mark updates with Rich Live. It makes no trading decisions.

To add an indicator, follow [in_rsi.py](in_rsi.py): create `in_name.py`
with `configure(options)` returning an `Indicator` with a unique display name,
ordered field labels, minimum candle count and calculation function. The
function takes an ordered tuple of `Candle` objects and returns one Decimal
per label. Register the factory in `INDICATORS` in [main.py](main.py) and
add the matching `[name]` table to the setup file. No feed or UI edits needed.

Run the offline tests from the project root:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s .\pyHypIn
```
