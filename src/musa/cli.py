import argparse
import getpass
import sys
import time
from typing import Any

from .config import BotConfig
from .engine import TradingEngine
from .state import RiskStateStore


def _load_mt5() -> Any:
    try:
        import MetaTrader5
    except ImportError as exc:
        raise RuntimeError(
            "MetaTrader5 is not installed. Install Musa on Windows with "
            "`python -m pip install -e .`."
        ) from exc
    return MetaTrader5


def _connect(mt5: Any) -> None:
    if not mt5.initialize():
        raise RuntimeError(f"Could not connect to MetaTrader 5: {mt5.last_error()}")


def _require_live_confirmation(mt5: Any, args: argparse.Namespace) -> None:
    account = mt5.account_info()
    if account is None:
        raise RuntimeError(f"Not connected to an MT5 account: {mt5.last_error()}")
    if (
        account.trade_mode == mt5.ACCOUNT_TRADE_MODE_REAL
        and not args.confirm_live_trading
    ):
        raise RuntimeError(
            "This is a real-money account. Repeat the command with "
            "--confirm-live-trading to authorize this run."
        )


def _link(mt5: Any, args: argparse.Namespace) -> None:
    login_text = input("MT5 account login: ").strip()
    if not login_text.isdigit():
        raise ValueError("MT5 account login must be numeric.")
    password = getpass.getpass("MT5 account password: ")
    server = input("MT5 broker server: ").strip()
    if not password or not server:
        raise ValueError("Password and broker server are required.")
    options: dict[str, Any] = {
        "login": int(login_text),
        "password": password,
        "server": server,
    }
    if args.terminal:
        options["path"] = args.terminal
    if not mt5.initialize(**options):
        raise RuntimeError(f"MT5 login failed: {mt5.last_error()}")
    account = mt5.account_info()
    if account is None:
        raise RuntimeError(f"Could not verify the logged-in account: {mt5.last_error()}")
    print(
        f"Connected to account {account.login} on {account.server} "
        f"(trade mode {account.trade_mode})."
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="musa", description="Local MetaTrader 5 trading bot"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    link = commands.add_parser("link", help="log in to an MT5 account")
    link.add_argument("--terminal", help="path to terminal64.exe, if not auto-detected")
    commands.add_parser("status", help="show the connected MT5 account")
    run = commands.add_parser("run", help="scan and trade the configured symbol")
    run.add_argument(
        "--watch",
        action="store_true",
        help="continue scanning once per new closed M5 bar",
    )
    run.add_argument(
        "--confirm-live-trading",
        action="store_true",
        help="authorize order placement on a real-money account",
    )
    close = commands.add_parser("close", help="close Musa-tagged positions only")
    close.add_argument(
        "--confirm-live-trading",
        action="store_true",
        help="authorize closing positions on a real-money account",
    )
    return parser


def main() -> None:
    args = _parser().parse_args()
    try:
        config = BotConfig.from_env()
        mt5 = _load_mt5()
        if args.command == "link":
            _link(mt5, args)
            return
        _connect(mt5)
        if args.command == "status":
            account = mt5.account_info()
            if account is None:
                raise RuntimeError(f"Could not read account: {mt5.last_error()}")
            print(
                f"Account: {account.login}\n"
                f"Server: {account.server}\n"
                f"Trade mode: {account.trade_mode}\n"
                f"Balance: {account.balance}\n"
                f"Equity: {account.equity}\n"
                f"Configured symbol: {config.symbol}"
            )
            return

        _require_live_confirmation(mt5, args)
        account = mt5.account_info()
        if account is None:
            raise RuntimeError(f"Could not read account: {mt5.last_error()}")
        state_file = config.state_file_for_account(account.login, account.server)
        engine = TradingEngine(mt5, config, RiskStateStore(state_file))
        if args.command == "close":
            print(engine.close_positions())
            return

        if not args.watch:
            print(engine.scan())
            return

        last_bar: int | None = None
        print("Watching for new closed M5 bars. Press Ctrl+C to stop.")
        try:
            while True:
                rates = mt5.copy_rates_from_pos(
                    config.symbol, mt5.TIMEFRAME_M5, 0, 2
                )
                if rates is None:
                    raise RuntimeError(f"Could not read market data: {mt5.last_error()}")
                if len(rates) >= 2:
                    closed_bar = int(rates[-2]["time"])
                    if closed_bar != last_bar:
                        last_bar = closed_bar
                        print(engine.scan(), flush=True)
                time.sleep(config.poll_seconds)
        except KeyboardInterrupt:
            print("\nStopped.")
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    finally:
        if "mt5" in locals():
            mt5.shutdown()


if __name__ == "__main__":
    main()
