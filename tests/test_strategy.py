import unittest

from musa.strategy import find_signal


def rates_for(closes):
    return [
        {
            "time": index,
            "close": close,
            "high": close + 1,
            "low": close - 1,
        }
        for index, close in enumerate(closes)
    ]


class StrategyTests(unittest.TestCase):
    def test_detects_upward_ema_crossover(self):
        signal = find_signal(rates_for([20] * 10 + [1] * 5 + [30]), 3, 5, 3)
        self.assertIsNotNone(signal)
        self.assertEqual(signal[0], "buy")
        self.assertGreater(signal[1], 0)

    def test_does_not_signal_without_a_crossover(self):
        self.assertIsNone(find_signal(rates_for([10] * 20), 3, 5, 3))


if __name__ == "__main__":
    unittest.main()
