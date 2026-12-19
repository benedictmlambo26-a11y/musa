import tempfile
import unittest
from datetime import date
from pathlib import Path

from musa.risk import drawdown_fraction, volume_for_risk
from musa.state import RiskStateStore


class RiskTests(unittest.TestCase):
    def test_drawdown_is_zero_when_equity_grows(self):
        self.assertEqual(drawdown_fraction(1000, 1100), 0)

    def test_drawdown_rejects_non_finite_equity(self):
        with self.assertRaisesRegex(ValueError, "Equity values"):
            drawdown_fraction(1000, float("nan"))

    def test_volume_rounds_down_to_broker_step(self):
        volume = volume_for_risk(
            risk_cash=100,
            loss_per_lot=30,
            min_volume=0.1,
            max_volume=10,
            volume_step=0.1,
        )
        self.assertEqual(volume, 3.3)
        self.assertLessEqual(volume * 30, 100)

    def test_volume_rejects_minimum_lot_over_risk_budget(self):
        with self.assertRaisesRegex(ValueError, "Minimum broker volume"):
            volume_for_risk(10, 200, 0.1, 10, 0.1)

    def test_daily_equity_baseline_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RiskStateStore(Path(directory) / "risk.json")
            day = date(2026, 12, 19)
            self.assertEqual(store.start_equity_for_day(day, 1000), 1000)
            self.assertEqual(store.start_equity_for_day(day, 900), 1000)

    def test_corrupt_state_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "risk.json"
            path.write_text("invalid", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "refusing to trade"):
                RiskStateStore(path).start_equity_for_day(date(2026, 12, 19), 1000)

    def test_non_finite_state_equity_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "risk.json"
            path.write_text(
                '{"utc_day":"2026-12-19","start_equity":NaN}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RuntimeError, "invalid equity"):
                RiskStateStore(path).start_equity_for_day(date(2026, 12, 19), 1000)


if __name__ == "__main__":
    unittest.main()
