import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from musa.config import BotConfig
from musa.engine import TradingEngine
from musa.state import RiskStateStore


class FakeMT5:
    TIMEFRAME_M5 = 5
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    POSITION_TYPE_BUY = 0
    TRADE_ACTION_DEAL = 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_RETURN = 2
    SYMBOL_FILLING_IOC = 2
    SYMBOL_FILLING_FOK = 1
    SYMBOL_TRADE_MODE_DISABLED = 0
    SYMBOL_TRADE_MODE_LONGONLY = 1
    SYMBOL_TRADE_MODE_SHORTONLY = 2
    SYMBOL_TRADE_MODE_CLOSEONLY = 3
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010

    def __init__(self, rates):
        self.rates = rates
        self.sent_requests = []
        self.symbol = SimpleNamespace(
            digits=5,
            point=0.00001,
            trade_stops_level=10,
            trade_mode=4,
            filling_mode=2,
            volume_min=0.1,
            volume_max=100,
            volume_step=0.1,
        )

    def account_info(self):
        return SimpleNamespace(
            equity=10000,
            trade_allowed=True,
            trade_expert=True,
        )

    def terminal_info(self):
        return SimpleNamespace(trade_allowed=True, tradeapi_disabled=False)

    def positions_get(self):
        return ()

    def symbol_select(self, symbol, selected):
        return True

    def symbol_info(self, symbol):
        return self.symbol

    def copy_rates_from_pos(self, symbol, timeframe, start, count):
        return self.rates

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(ask=1.3001, bid=1.3)

    def order_calc_profit(self, order_type, symbol, volume, open_price, close_price):
        direction = 1 if order_type == self.ORDER_TYPE_BUY else -1
        return (close_price - open_price) * direction * volume * 1000

    def order_check(self, request):
        return SimpleNamespace(retcode=0, comment="ok")

    def order_send(self, request):
        self.sent_requests.append(request)
        return SimpleNamespace(
            retcode=self.TRADE_RETCODE_DONE,
            comment="done",
            volume=request["volume"],
        )

    def last_error(self):
        return "fake error"


def rate_rows(closes):
    rows = [
        {
            "time": index,
            "close": close,
            "high": close + 0.01,
            "low": close - 0.01,
        }
        for index, close in enumerate(closes)
    ]
    return rows + [rows[-1]]


class EngineTests(unittest.TestCase):
    def test_entry_has_stop_and_risk_sized_volume(self):
        mt5 = FakeMT5(rate_rows([1.2] * 10 + [1.0] * 5 + [1.3]))
        with tempfile.TemporaryDirectory() as directory:
            config = BotConfig(
                symbol="EURUSD",
                risk_per_trade=0.005,
                max_daily_drawdown=0.02,
                magic=26001,
                state_file=Path(directory) / "risk.json",
                fast_ema=2,
                slow_ema=3,
                atr_period=2,
            )
            result = TradingEngine(
                mt5, config, RiskStateStore(config.state_file)
            ).scan()

        self.assertIn("BUY EURUSD", result)
        self.assertEqual(len(mt5.sent_requests), 1)
        request = mt5.sent_requests[0]
        self.assertGreater(request["sl"], 0)
        self.assertGreater(request["tp"], request["price"])
        self.assertLessEqual(request["volume"], 0.1)
        self.assertEqual(request["magic"], config.magic)


if __name__ == "__main__":
    unittest.main()
