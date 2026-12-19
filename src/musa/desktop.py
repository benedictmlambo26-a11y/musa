import os
import queue
import threading
import tkinter as tk
from dataclasses import replace
from tkinter import messagebox, ttk
from typing import Any, Callable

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


class MusaDesktop:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Trade Bot 1.1 - MetaTrader 5")
        self.root.geometry("760x640")
        self.root.minsize(620, 520)

        self.config = BotConfig.from_env()
        self.mt5: Any | None = None
        self.worker: threading.Thread | None = None
        self.task_generation = 0
        self.stop_event = threading.Event()
        self.events: queue.Queue[tuple[str, str]] = queue.Queue()

        self.login = tk.StringVar()
        self.server = tk.StringVar()
        self.password = tk.StringVar()
        self.symbol = tk.StringVar(value=self.config.symbol)
        self.fast_ema = tk.StringVar(value=str(self.config.fast_ema))
        self.slow_ema = tk.StringVar(value=str(self.config.slow_ema))
        self.atr_period = tk.StringVar(value=str(self.config.atr_period))
        self.atr_multiplier = tk.StringVar(value=str(self.config.atr_multiplier))
        self.reward_risk = tk.StringVar(value=str(self.config.reward_risk))
        self.status = tk.StringVar(value="Not connected")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._request_close)
        self.root.after(100, self._drain_events)

    def _build_ui(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        page = ttk.Frame(self.root, padding=16)
        page.grid(sticky="nsew")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)

        ttk.Label(
            page, text="Trade Bot 1.1", font=("TkDefaultFont", 18, "bold")
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            page,
            text="Local MT5 connection - real-account actions require confirmation",
        ).grid(row=1, column=0, sticky="w", pady=(2, 14))

        account = ttk.LabelFrame(page, text="MetaTrader account", padding=10)
        account.grid(row=2, column=0, sticky="ew")
        account.columnconfigure(1, weight=1)
        self._field(account, "Login", self.login, 0)
        self._field(account, "Server", self.server, 1)
        self._field(account, "Password", self.password, 2, show="*")
        ttk.Button(account, text="Link account", command=self._link_account).grid(
            row=0, column=2, rowspan=3, padx=(12, 0), sticky="ns"
        )
        ttk.Label(account, textvariable=self.status).grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )
        ttk.Button(
            account, text="Refresh status", command=self._refresh_status
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))

        settings = ttk.LabelFrame(page, text="Strategy settings", padding=10)
        settings.grid(row=3, column=0, sticky="new", pady=(12, 0))
        for column in range(6):
            settings.columnconfigure(column, weight=1)
        self._field(settings, "Symbol", self.symbol, 0, column=0)
        self._field(settings, "Fast EMA", self.fast_ema, 0, column=2)
        self._field(settings, "Slow EMA", self.slow_ema, 0, column=4)
        self._field(settings, "ATR period", self.atr_period, 2, column=0)
        self._field(settings, "Stop ATR", self.atr_multiplier, 2, column=2)
        self._field(settings, "Reward/risk", self.reward_risk, 2, column=4)
        ttk.Label(
            settings,
            text=(
                f"Risk cap: {self.config.risk_per_trade:.2%} per trade | "
                f"{self.config.max_daily_drawdown:.2%} daily drawdown"
            ),
        ).grid(row=4, column=0, columnspan=6, sticky="w", pady=(8, 0))

        actions = ttk.LabelFrame(page, text="Trading controls", padding=10)
        actions.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        for column in range(4):
            actions.columnconfigure(column, weight=1)
        ttk.Button(actions, text="Run one scan", command=self._run_once).grid(
            row=0, column=0, padx=4, sticky="ew"
        )
        ttk.Button(actions, text="Start auto-trading", command=self._start_watching).grid(
            row=0, column=1, padx=4, sticky="ew"
        )
        ttk.Button(actions, text="Stop", command=self.stop_event.set).grid(
            row=0, column=2, padx=4, sticky="ew"
        )
        ttk.Button(
            actions, text="Close Musa positions", command=self._close_positions
        ).grid(row=0, column=3, padx=4, sticky="ew")

        log_frame = ttk.LabelFrame(page, text="Activity", padding=8)
        log_frame.grid(row=5, column=0, sticky="nsew", pady=(12, 0))
        page.rowconfigure(5, weight=1)
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log = tk.Text(log_frame, height=10, wrap="word", state="disabled")
        self.log.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scrollbar.set)

    @staticmethod
    def _field(
        parent: ttk.LabelFrame,
        label: str,
        variable: tk.StringVar,
        row: int,
        column: int = 0,
        show: str | None = None,
    ) -> None:
        ttk.Label(parent, text=label).grid(
            row=row, column=column, sticky="w", padx=(0, 6), pady=4
        )
        entry = ttk.Entry(parent, textvariable=variable, show=show)
        entry.grid(
            row=row,
            column=column + 1,
            sticky="ew",
            padx=(0, 12),
            pady=4,
        )

    def _current_config(self) -> BotConfig:
        config = replace(
            self.config,
            symbol=self.symbol.get().strip(),
            fast_ema=int(self.fast_ema.get()),
            slow_ema=int(self.slow_ema.get()),
            atr_period=int(self.atr_period.get()),
            atr_multiplier=float(self.atr_multiplier.get()),
            reward_risk=float(self.reward_risk.get()),
        )
        config.validate()
        return config

    def _link_account(self) -> None:
        login = self.login.get().strip()
        server = self.server.get().strip()
        password = self.password.get()
        if not login.isdigit() or not server or not password:
            messagebox.showerror(
                "Missing account details",
                "Enter a numeric login, broker server, and password.",
                parent=self.root,
            )
            return
        self.password.set("")
        self._launch(
            lambda: self._link(login, server, password),
            "Connecting to MT5...",
        )

    def _link(self, login: str, server: str, password: str) -> str:
        mt5 = _load_mt5()
        if not mt5.initialize(
            login=int(login),
            password=password,
            server=server,
        ):
            raise RuntimeError(f"MT5 login failed: {mt5.last_error()}")
        account = mt5.account_info()
        if account is None:
            raise RuntimeError(f"Could not verify the account: {mt5.last_error()}")
        self.mt5 = mt5
        return self._account_status(account, mt5)

    def _refresh_status(self) -> None:
        self._launch(self._read_status, "Reading account status...")

    def _read_status(self) -> str:
        mt5 = self._connection()
        account = mt5.account_info()
        if account is None:
            raise RuntimeError(f"Could not read the account: {mt5.last_error()}")
        return self._account_status(account, mt5)

    @staticmethod
    def _account_status(account: Any, mt5: Any) -> str:
        mode = (
            "REAL MONEY"
            if account.trade_mode == mt5.ACCOUNT_TRADE_MODE_REAL
            else "DEMO/CONTEST"
        )
        return (
            f"Connected | {mode} | account {account.login} | {account.server} | "
            f"balance {account.balance:g} | equity {account.equity:g}"
        )

    def _run_once(self) -> None:
        if not messagebox.askyesno(
            "Authorize trade scan",
            "This scan may place a market order if a signal is present. "
            "Real-account trades use the configured risk limits. Continue?",
            parent=self.root,
        ):
            return
        try:
            config = self._current_config()
        except ValueError as exc:
            messagebox.showerror("Invalid settings", str(exc), parent=self.root)
            return
        self._launch(lambda: self._engine(config).scan(), "Scanning...")

    def _start_watching(self) -> None:
        if not messagebox.askyesno(
            "Authorize automatic trading",
            "Trade Bot 1.1 will scan each new closed five-minute bar and may place "
            "orders automatically until you press Stop. Continue?",
            parent=self.root,
        ):
            return
        try:
            config = self._current_config()
        except ValueError as exc:
            messagebox.showerror("Invalid settings", str(exc), parent=self.root)
            return
        self.stop_event.clear()
        self._launch(lambda: self._watch(config), "Auto-trading started.")

    def _watch(self, config: BotConfig) -> str:
        engine = self._engine(config)
        mt5 = self.mt5
        last_bar: int | None = None
        while not self.stop_event.is_set():
            rates = mt5.copy_rates_from_pos(config.symbol, mt5.TIMEFRAME_M5, 0, 2)
            if rates is None:
                raise RuntimeError(f"Could not read market data: {mt5.last_error()}")
            if len(rates) >= 2:
                closed_bar = int(rates[-2]["time"])
                if closed_bar != last_bar:
                    last_bar = closed_bar
                    self.events.put(("log", engine.scan()))
            self.stop_event.wait(config.poll_seconds)
        return "Auto-trading stopped."

    def _close_positions(self) -> None:
        if not messagebox.askyesno(
            "Close Musa positions",
            "Close open positions tagged with this app's magic number? "
            "This may realize a loss. Manual positions will not be closed.",
            parent=self.root,
        ):
            return
        try:
            config = self._current_config()
        except ValueError as exc:
            messagebox.showerror("Invalid settings", str(exc), parent=self.root)
            return
        self._launch(
            lambda: self._engine(config).close_positions(),
            "Closing positions...",
        )

    def _engine(self, config: BotConfig) -> TradingEngine:
        mt5 = self._connection()
        account = mt5.account_info()
        if account is None:
            raise RuntimeError(f"Could not read the account: {mt5.last_error()}")
        state_file = config.state_file_for_account(account.login, account.server)
        return TradingEngine(mt5, config, RiskStateStore(state_file))

    def _connection(self) -> Any:
        mt5 = self.mt5 or _load_mt5()
        if not mt5.initialize():
            raise RuntimeError(f"Could not connect to MetaTrader 5: {mt5.last_error()}")
        self.mt5 = mt5
        return mt5

    def _launch(self, operation: Callable[[], str], initial_message: str) -> None:
        if self.worker is not None and self.worker.is_alive():
            messagebox.showinfo(
                "Operation in progress",
                "Wait for the current operation to finish or stop auto-trading.",
                parent=self.root,
            )
            return
        self.events.put(("log", initial_message))
        self.task_generation += 1
        generation = self.task_generation
        self.worker = threading.Thread(
            target=self._worker_entry,
            args=(operation, generation),
            daemon=True,
        )
        self.worker.start()

    def _worker_entry(
        self, operation: Callable[[], str], generation: int
    ) -> None:
        try:
            self.events.put(("log", operation()))
        except (RuntimeError, ValueError, OSError, ImportError) as exc:
            self.events.put(("error", str(exc)))
        finally:
            self.events.put(("done", str(generation)))

    def _drain_events(self) -> None:
        try:
            while True:
                kind, message = self.events.get_nowait()
                if kind == "log":
                    self._append_log(message)
                    if message.startswith("Connected |"):
                        self.status.set(message)
                elif kind == "error":
                    self._append_log(f"ERROR: {message}")
                    messagebox.showerror("Trade Bot 1.1 error", message, parent=self.root)
                elif kind == "done":
                    if message == str(self.task_generation):
                        self.worker = None
        except queue.Empty:
            pass
        self.root.after(100, self._drain_events)

    def _append_log(self, message: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", message + os.linesep)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _request_close(self) -> None:
        self.stop_event.set()
        self._wait_for_close()

    def _wait_for_close(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            self.root.after(100, self._wait_for_close)
            return
        if self.mt5 is not None:
            self.mt5.shutdown()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    try:
        MusaDesktop(root)
    except (RuntimeError, ValueError, OSError) as exc:
        messagebox.showerror("Trade Bot 1.1 configuration error", str(exc), parent=root)
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()
