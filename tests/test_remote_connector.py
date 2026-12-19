import contextlib
import io
import unittest
from pathlib import Path
from types import SimpleNamespace

from musa.config import BotConfig
from musa.remote_connector import (
    KEYRING_SERVICE,
    RemoteTradingConnector,
    SupabaseBridge,
)


class FakeKeyring:
    def __init__(self):
        self.values = {}

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, password):
        self.values[(service, username)] = password


class FakeBridge(SupabaseBridge):
    def __init__(self, keyring):
        super().__init__(
            "https://example.supabase.co",
            "public-anon-key",
            "owner@example.test",
            keyring,
        )
        self.responses = []

    def _request(self, path, payload, authenticated=True):
        return self.responses.pop(0)


class RemoteConnectorTests(unittest.TestCase):
    def make_connector(self, allow_remote_auto):
        config = BotConfig(
            symbol="EURUSD",
            risk_per_trade=0.005,
            max_daily_drawdown=0.02,
            magic=26001,
            state_file=Path("risk.json"),
        )
        return RemoteTradingConnector(
            FakeBridge(FakeKeyring()),
            SimpleNamespace(),
            config,
            allow_remote_auto,
            "test-device",
        )

    def test_remote_auto_requires_local_opt_in(self):
        connector = self.make_connector(allow_remote_auto=False)
        with self.assertRaisesRegex(RuntimeError, "--allow-remote-auto"):
            connector._execute("start_auto")
        self.assertFalse(connector.auto_enabled)

    def test_remote_bridge_rejects_insecure_public_endpoint(self):
        with self.assertRaisesRegex(ValueError, "must use HTTPS"):
            SupabaseBridge(
                "http://supabase.example.com",
                "public-anon-key",
                "owner@example.test",
                FakeKeyring(),
            )

    def test_remote_auto_starts_only_after_local_opt_in(self):
        connector = self.make_connector(allow_remote_auto=True)
        result = connector._execute("start_auto")
        self.assertIn("Automatic strategy enabled", result)
        self.assertTrue(connector.auto_enabled)

    def test_email_otp_session_saves_only_the_refresh_token(self):
        keyring = FakeKeyring()
        bridge = FakeBridge(keyring)
        bridge.responses.append(
            {
                "access_token": "temporary-access",
                "refresh_token": "credential-manager-refresh",
                "expires_in": 3600,
            }
        )
        bridge.verify_otp("123456")
        self.assertEqual(bridge.access_token, "temporary-access")
        self.assertEqual(
            keyring.get_password(KEYRING_SERVICE, "owner@example.test"),
            "credential-manager-refresh",
        )

    def test_unconfirmed_commands_are_failed_without_execution(self):
        connector = self.make_connector(allow_remote_auto=True)
        connector.bridge.claim_command = lambda _device_id: {
            "command_id": "command-1",
            "action": "start_auto",
            "confirmed": False,
        }
        finished = []
        connector.bridge.finish_command = lambda *args: finished.append(args)
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            connector._process_next_command()
        self.assertFalse(connector.auto_enabled)
        self.assertEqual(finished[0][1], "failed")
        self.assertIn("explicit user confirmation", finished[0][2])


if __name__ == "__main__":
    unittest.main()
