import unittest
from pathlib import Path

from musa.config import BotConfig


class ConfigTests(unittest.TestCase):
    def test_risk_limits_cannot_exceed_documented_caps(self):
        config = BotConfig(
            symbol="EURUSD",
            risk_per_trade=0.006,
            max_daily_drawdown=0.02,
            magic=26001,
            state_file=Path("risk.json"),
        )
        with self.assertRaisesRegex(ValueError, "at most 0.005"):
            config.validate()


if __name__ == "__main__":
    unittest.main()
