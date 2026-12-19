import argparse
import json
import math
import os
import platform
import socket
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .config import BotConfig
from .engine import TradingEngine
from .state import RiskStateStore

KEYRING_SERVICE = "Trade Bot 1.1 Supabase"
POLL_SECONDS = 2
HEARTBEAT_SECONDS = 20


class SupabaseBridge:
    def __init__(self, url: str, anon_key: str, email: str, keyring: Any):
        parsed_url = urlparse(url)
        if parsed_url.scheme != "https" and parsed_url.hostname not in {
            "localhost",
            "127.0.0.1",
        }:
            raise ValueError("SUPABASE_URL must use HTTPS.")
        if not parsed_url.netloc or not anon_key or not email:
            raise ValueError("Supabase URL, anon key, and owner email are required.")
        self.url = url.rstrip("/")
        self.anon_key = anon_key
        self.email = email.strip().lower()
        self.keyring = keyring
        self.access_token: str | None = None
        self.refresh_token: str | None = None
        self.access_expires_at = 0.0

    @classmethod
    def from_env(cls, email: str) -> "SupabaseBridge":
        try:
            import keyring
        except ImportError as exc:
            raise RuntimeError(
                "Install remote connector support with `pip install .[remote]`."
            ) from exc
        return cls(
            os.environ.get("SUPABASE_URL", ""),
            os.environ.get("SUPABASE_ANON_KEY", ""),
            email,
            keyring,
        )

    def request_otp(self) -> None:
        self._request(
            "/auth/v1/otp",
            {"email": self.email, "create_user": True},
            authenticated=False,
        )

    def verify_otp(self, token: str) -> None:
        session = self._request(
            "/auth/v1/verify",
            {"type": "email", "email": self.email, "token": token},
            authenticated=False,
        )
        self._set_session(session)
        self.keyring.set_password(KEYRING_SERVICE, self.email, self.refresh_token)

    def restore_session(self) -> None:
        refresh_token = self.keyring.get_password(KEYRING_SERVICE, self.email)
        if not refresh_token:
            raise RuntimeError(
                "No saved Supabase session. Run `musa-connector login` first."
            )
        session = self._request(
            "/auth/v1/token?grant_type=refresh_token",
            {"refresh_token": refresh_token},
            authenticated=False,
        )
        self._set_session(session)
        self.keyring.set_password(KEYRING_SERVICE, self.email, self.refresh_token)

    def register_device(self, name: str) -> str:
        stored_id = self.keyring.get_password(
            KEYRING_SERVICE, f"device:{self.email}"
        )
        device_id = str(uuid.UUID(stored_id)) if stored_id else None
        result = self._request(
            "/rest/v1/rpc/register_trading_device",
            {"p_name": name, "p_device_id": device_id},
        )
        if isinstance(result, list):
            result = result[0] if result else None
        if not isinstance(result, str):
            raise RuntimeError("Supabase did not return a connector device ID.")
        device_id = str(uuid.UUID(result))
        self.keyring.set_password(
            KEYRING_SERVICE, f"device:{self.email}", device_id
        )
        return device_id

    def heartbeat(self, device_id: str, snapshot: dict[str, Any]) -> None:
        self._request(
            "/rest/v1/rpc/heartbeat_trading_device",
            {"p_device_id": device_id, "p_snapshot": snapshot},
        )

    def claim_command(self, device_id: str) -> dict[str, Any] | None:
        result = self._request(
            "/rest/v1/rpc/claim_trading_command",
            {"p_device_id": device_id},
        )
        if not result:
            return None
        if not isinstance(result, list) or not isinstance(result[0], dict):
            raise RuntimeError("Supabase returned an invalid command response.")
        return result[0]

    def finish_command(
        self, command_id: str, status: str, result: str
    ) -> None:
        self._request(
            "/rest/v1/rpc/finish_trading_command",
            {
                "p_command_id": command_id,
                "p_status": status,
                "p_result": result[:2000],
            },
        )

    def _set_session(self, session: dict[str, Any]) -> None:
        try:
            self.access_token = session["access_token"]
            self.refresh_token = session["refresh_token"]
            lifetime = int(session["expires_in"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("Supabase returned an invalid authentication session.") from exc
        self.access_expires_at = time.monotonic() + lifetime

    def _refresh_if_needed(self) -> None:
        if self.access_token and time.monotonic() < self.access_expires_at - 60:
            return
        if not self.refresh_token:
            raise RuntimeError("Supabase session is missing; sign in again.")
        session = self._request(
            "/auth/v1/token?grant_type=refresh_token",
            {"refresh_token": self.refresh_token},
            authenticated=False,
        )
        self._set_session(session)
        self.keyring.set_password(KEYRING_SERVICE, self.email, self.refresh_token)

    def _request(
        self,
        path: str,
        payload: dict[str, Any],
        authenticated: bool = True,
    ) -> Any:
        if authenticated:
            self._refresh_if_needed()
        headers = {
            "apikey": self.anon_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if authenticated:
            if not self.access_token:
                raise RuntimeError("Supabase session is missing; sign in again.")
            headers["Authorization"] = f"Bearer {self.access_token}"
        request = Request(
            f"{self.url}{path}",
            data=json.dumps(payload, allow_nan=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=15) as response:
                raw = response.read()
        except HTTPError as exc:
            details = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"Supabase request failed with HTTP {exc.code}: {details[:500]}"
            ) from exc
        except (URLError, TimeoutError) as exc:
            raise RuntimeError(f"Could not reach Supabase: {exc}") from exc
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Supabase returned an invalid JSON response.") from exc


class RemoteTradingConnector:
    def __init__(
        self,
        bridge: SupabaseBridge,
        mt5: Any,
        config: BotConfig,
        allow_remote_auto: bool,
        device_name: str,
    ):
        self.bridge = bridge
        self.mt5 = mt5
        self.config = config
        self.allow_remote_auto = allow_remote_auto
        self.device_name = device_name
        self.device_id: str | None = None
        self.auto_enabled = False
        self.last_bar: int | None = None
        self.engine: TradingEngine | None = None

    def run(self) -> None:
        if not self.mt5.initialize():
            raise RuntimeError(
                f"Could not connect to the local MetaTrader terminal: {self.mt5.last_error()}"
            )
        try:
            account = self.mt5.account_info()
            if account is None:
                raise RuntimeError(
                    f"Could not read the connected MT5 account: {self.mt5.last_error()}"
                )
            state_file = self.config.state_file_for_account(
                account.login, account.server
            )
            self.engine = TradingEngine(
                self.mt5, self.config, RiskStateStore(state_file)
            )
            self.device_id = self.bridge.register_device(self.device_name)
            print(f"Remote connector online as device {self.device_id}.")
            print(
                f"MT5 account {account.login} on {account.server}; "
                f"mode {account.trade_mode}."
            )

            next_heartbeat = 0.0
            while True:
                now = time.monotonic()
                if now >= next_heartbeat:
                    self._send_heartbeat()
                    next_heartbeat = now + HEARTBEAT_SECONDS
                self._process_next_command()
                if self.auto_enabled:
                    self._scan_new_bar()
                time.sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            print("\nRemote connector stopped.")
        finally:
            self.mt5.shutdown()

    def _process_next_command(self) -> None:
        command = self.bridge.claim_command(self.device_id)
        if command is None:
            return
        command_id = str(command.get("command_id", ""))
        try:
            if not command.get("confirmed"):
                raise RuntimeError("Command has no explicit user confirmation.")
            result = self._execute(str(command.get("action", "")))
            self.bridge.finish_command(command_id, "completed", result)
            print(f"{command['action']}: {result}")
        except (RuntimeError, ValueError, OSError) as exc:
            self.bridge.finish_command(command_id, "failed", str(exc))
            print(f"Command {command_id} failed: {exc}", file=sys.stderr)

    def _execute(self, action: str) -> str:
        if action == "scan_once":
            return self.engine.scan()
        if action == "start_auto":
            if not self.allow_remote_auto:
                raise RuntimeError(
                    "Remote auto-trading is disabled. Restart with "
                    "--allow-remote-auto after reviewing the strategy and risk limits."
                )
            self.auto_enabled = True
            self.last_bar = None
            return "Automatic strategy enabled; it will scan the next closed M5 bar."
        if action == "stop_auto":
            self.auto_enabled = False
            return "Automatic strategy stopped."
        if action == "close_positions":
            return self.engine.close_positions()
        raise ValueError(f"Unsupported remote action: {action}")

    def _scan_new_bar(self) -> None:
        rates = self.mt5.copy_rates_from_pos(
            self.config.symbol, self.mt5.TIMEFRAME_M5, 0, 2
        )
        if rates is None:
            raise RuntimeError(f"Could not read market data: {self.mt5.last_error()}")
        if len(rates) < 2:
            return
        closed_bar = int(rates[-2]["time"])
        if self.last_bar is None:
            self.last_bar = closed_bar
            return
        if closed_bar != self.last_bar:
            self.last_bar = closed_bar
            print(self.engine.scan())

    def _send_heartbeat(self) -> None:
        account = self.mt5.account_info()
        if account is None:
            raise RuntimeError(
                f"Could not read MT5 account status: {self.mt5.last_error()}"
            )
        values = (
            float(account.balance),
            float(account.equity),
        )
        if not all(math.isfinite(value) for value in values):
            raise RuntimeError("MT5 account returned invalid balance/equity.")
        self.bridge.heartbeat(
            self.device_id,
            {
                "login": str(account.login),
                "server": str(account.server),
                "trade_mode": int(account.trade_mode),
                "balance": values[0],
                "equity": values[1],
                "auto_trading": self.auto_enabled,
            },
        )


def _load_keyring() -> Any:
    try:
        import keyring
    except ImportError as exc:
        raise RuntimeError(
            "Install remote connector support with `pip install .[remote]`."
        ) from exc
    return keyring


def _email(args: argparse.Namespace) -> str:
    email = (args.email or os.environ.get("MUSA_REMOTE_EMAIL") or input("Email: ")).strip()
    if "@" not in email:
        raise ValueError("Enter a valid email address.")
    return email


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="musa-connector",
        description="Secure Supabase bridge to a local Windows MT5 terminal",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    login = commands.add_parser("login", help="authenticate this connector by email OTP")
    login.add_argument("--email", help="Supabase Auth email; may also use MUSA_REMOTE_EMAIL")
    run = commands.add_parser("run", help="connect MT5 and process remote commands")
    run.add_argument("--email", help="Supabase Auth email; may also use MUSA_REMOTE_EMAIL")
    run.add_argument("--device-name", default=socket.gethostname())
    run.add_argument(
        "--allow-remote-auto",
        action="store_true",
        help="allow confirmed remote commands to start automatic strategy mode",
    )
    return parser


def main() -> None:
    args = _parser().parse_args()
    try:
        if platform.system() != "Windows":
            raise RuntimeError(
                "The MT5 execution connector must run on Windows with the desktop terminal installed."
            )
        email = _email(args)
        bridge = SupabaseBridge.from_env(email)
        if args.command == "login":
            bridge.request_otp()
            token = input(f"Enter the one-time code sent to {email}: ").strip()
            if not token:
                raise ValueError("A one-time email code is required.")
            bridge.verify_otp(token)
            print("Connector authentication saved in Windows Credential Manager.")
            return

        bridge.restore_session()
        try:
            import MetaTrader5
        except ImportError as exc:
            raise RuntimeError(
                "MetaTrader5 is not installed. Install this connector on Windows "
                "with `pip install .[remote]`."
            ) from exc
        config = BotConfig.from_env()
        connector = RemoteTradingConnector(
            bridge,
            MetaTrader5,
            config,
            args.allow_remote_auto,
            args.device_name.strip() or socket.gethostname(),
        )
        connector.run()
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
