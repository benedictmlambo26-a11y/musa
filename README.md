# Trade Bot 1.1

Trade Bot 1.1 is a local desktop app for MetaTrader 5, built on the Musa trading
engine. It connects to a MetaTrader 5 terminal installed on Windows, scans one
configured symbol on closed five-minute bars, and can open or close only
positions carrying its configured magic number. A command-line interface is
also included.

The included EMA-crossover strategy is an example, not investment advice or a
promise of profit. Trading can lose money. Stop orders do not cap losses during
gaps, slippage, outages, or broker execution failures. Use a demo account first
and consider a dedicated account for the bot.

## Requirements and installation

- Windows with the MetaTrader 5 desktop terminal installed and logged into the
  intended account.
- Python 3.11 or newer.

From this directory, install Trade Bot 1.1 and its Windows-only MT5 dependency:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

## Windows executable

The Windows build is produced by the `Build Trade Bot 1.1 for Windows` GitHub
Actions workflow. Run it from the repository's **Actions** tab to download a
Windows x64 archive (available for 30 days). To publish a permanent GitHub
release, push a tag named `trade-bot-v1.1.0` or another `trade-bot-v*` version.
Extract the archive and launch `TradeBot1.1.exe`.

The executable still requires the MetaTrader 5 desktop terminal on the same
Windows computer. It does not contain account credentials. The build is
unsigned; Windows SmartScreen may display a warning.

Set the symbol to one available in the connected broker's Market Watch. Broker
symbol suffixes (for example, `EURUSD.a`) are common. Launch the desktop UI:

```powershell
$env:MUSA_SYMBOL = "EURUSD"
trade-bot
```

The desktop app has fields to link an account, view account status, run a
one-time scan, start/stop continuous scanning, and close Musa-tagged positions.
The password is not saved by Musa. MetaTrader may retain its own terminal
session; verify the account shown in the app before proceeding. You can also
use `musa link` and the CLI commands below.

## Risk controls

- Estimated price risk per trade defaults to 0.5% of current equity; the stop
  distance is based on two ATRs and the take-profit is set at two times that
  stop distance. Commission, swaps, spread changes, and slippage may increase
  actual losses.
- Position volume is calculated in account currency using MT5's profit
  calculator, rounded down to the broker's volume step, and rejected if even
  the broker's minimum lot would exceed the risk budget.
- Trading stops for the UTC day when equity drawdown reaches 2% of the
  persisted equity at the bot's first run that day. State is kept separately
  for each account; Musa fails closed if that state file is unreadable.
  The daily limit blocks new entries; it does not automatically close an
  already-open position.
- At most one Musa position may be open at a time. A non-Musa position in the
  configured symbol blocks new entries. Only positions tagged with Musa's
  magic number can be closed.
- The risk percentages can be lowered but cannot be configured above 0.5% per
  trade or 2% daily drawdown.
- In the CLI, real-account opens and closes require
  `--confirm-live-trading`; demo accounts do not require the flag. The desktop
  app asks for confirmation before trade-capable actions on any account.

These controls reduce some avoidable risks; they cannot guarantee a maximum
loss or prevent losses beyond a stop in fast or illiquid markets. Do not run
multiple bot instances against the same account. On a netting account, use a
dedicated account/symbol: the broker may combine bot and manual trades into a
single position.

## Commands

```powershell
trade-bot
musa-desktop                             # alternate desktop launcher
musa status
musa run                                  # one demo scan; may open a trade
musa run --confirm-live-trading           # one scan on a real account
musa run --watch --confirm-live-trading   # continuously scan a real account
musa close --confirm-live-trading         # close Musa-tagged positions only
```

`musa run --watch` checks once per new closed M5 bar. Use Ctrl+C to stop it.
`musa close` does not close manual trades. Musa does not persist account
passwords. The desktop app asks for confirmation before every action that can
trade; confirming continuous mode permits automatic entries until stopped.

Optional environment settings:

| Variable | Default | Description |
| --- | --- | --- |
| `MUSA_SYMBOL` | `EURUSD` | Broker's exact symbol name |
| `MUSA_RISK_PER_TRADE` | `0.005` | Fraction of equity at risk, at most `0.005` |
| `MUSA_MAX_DAILY_DRAWDOWN` | `0.02` | Daily drawdown fraction, at most `0.02` |
| `MUSA_MAGIC` | `26001` | MT5 magic number used to identify Musa positions |
| `MUSA_STATE_FILE` | `~/.musa/risk-state.json` | Persisted UTC daily-equity baseline |
| `MUSA_FAST_EMA` | `12` | Fast EMA period |
| `MUSA_SLOW_EMA` | `26` | Slow EMA period; must exceed the fast period |
| `MUSA_ATR_PERIOD` | `14` | ATR lookback period |
| `MUSA_ATR_MULTIPLIER` | `2` | ATR multiple used for the stop distance |
| `MUSA_REWARD_RISK` | `2` | Take-profit distance divided by stop distance |
| `MUSA_POLL_SECONDS` | `15` | Watch-loop polling interval in seconds |

Run the unit tests (no MT5 terminal required):

```powershell
python -m unittest discover -s tests -v
```
