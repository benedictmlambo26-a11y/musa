from datetime import datetime, timezone
from typing import Any

from .config import BotConfig
from .risk import drawdown_fraction, volume_for_risk
from .state import RiskStateStore
from .strategy import find_signal


class TradingEngine:
    def __init__(self, mt5: Any, config: BotConfig, state: RiskStateStore):
        self.mt5 = mt5
        self.config = config
        self.state = state

    def scan(self) -> str:
        account = self._account()
        self._check_trading_enabled(account)
        positions = self._positions()
        bot_positions = [
            position
            for position in positions
            if int(position.magic) == self.config.magic
        ]
        if bot_positions:
            return "Musa already has an open position; skipping entry."
        if any(position.symbol == self.config.symbol for position in positions):
            return (
                f"A non-Musa position already uses {self.config.symbol}; "
                "skipping to avoid interfering with it."
            )

        start_equity = self.state.start_equity_for_day(
            datetime.now(timezone.utc).date(), float(account.equity)
        )
        loss_fraction = drawdown_fraction(start_equity, float(account.equity))
        if loss_fraction >= self.config.max_daily_drawdown:
            return (
                f"Daily drawdown limit reached ({loss_fraction:.2%}); "
                "Musa will not open another position today."
            )

        if not self.mt5.symbol_select(self.config.symbol, True):
            raise RuntimeError(f"Could not select symbol {self.config.symbol}: {self.mt5.last_error()}")
        symbol = self.mt5.symbol_info(self.config.symbol)
        if symbol is None:
            raise RuntimeError(f"Symbol information unavailable for {self.config.symbol}.")

        count = max(
            self.config.slow_ema * 5 + 2,
            self.config.atr_period + 3,
        )
        rates = self.mt5.copy_rates_from_pos(
            self.config.symbol, self.mt5.TIMEFRAME_M5, 0, count
        )
        if rates is None:
            raise RuntimeError(f"Could not read market data: {self.mt5.last_error()}")
        signal = find_signal(
            rates[:-1],
            self.config.fast_ema,
            self.config.slow_ema,
            self.config.atr_period,
        )
        if signal is None:
            return "No new EMA-crossover signal on the last closed M5 bar."

        direction, atr, bar_time = signal
        tick = self.mt5.symbol_info_tick(self.config.symbol)
        if tick is None:
            raise RuntimeError(f"Could not read the latest quote: {self.mt5.last_error()}")
        order_type = (
            self.mt5.ORDER_TYPE_BUY if direction == "buy" else self.mt5.ORDER_TYPE_SELL
        )
        entry = float(tick.ask if direction == "buy" else tick.bid)
        stop_distance = atr * self.config.atr_multiplier
        if direction == "buy":
            stop = entry - stop_distance
            take_profit = entry + stop_distance * self.config.reward_risk
        else:
            stop = entry + stop_distance
            take_profit = entry - stop_distance * self.config.reward_risk

        digits = int(symbol.digits)
        point = float(symbol.point)
        minimum_stop = int(getattr(symbol, "trade_stops_level", 0)) * point
        if point <= 0 or min(entry, stop, take_profit) <= 0:
            raise RuntimeError("Broker returned invalid quote or symbol precision.")
        if stop_distance < minimum_stop or stop_distance * self.config.reward_risk < minimum_stop:
            return "Broker's minimum stop distance is larger than this signal's stops; skipping."
        stop = round(stop, digits)
        take_profit = round(take_profit, digits)
        if direction == "buy" and not stop < entry < take_profit:
            return "Rounded stop or take-profit is invalid; skipping signal."
        if direction == "sell" and not take_profit < entry < stop:
            return "Rounded stop or take-profit is invalid; skipping signal."

        trade_mode = int(symbol.trade_mode)
        if trade_mode == self.mt5.SYMBOL_TRADE_MODE_DISABLED:
            return f"Trading is disabled for {self.config.symbol}."
        if trade_mode == self.mt5.SYMBOL_TRADE_MODE_CLOSEONLY:
            return f"{self.config.symbol} is close-only."
        if (
            direction == "buy"
            and trade_mode == self.mt5.SYMBOL_TRADE_MODE_SHORTONLY
        ) or (
            direction == "sell"
            and trade_mode == self.mt5.SYMBOL_TRADE_MODE_LONGONLY
        ):
            return f"Broker does not allow {direction} orders for {self.config.symbol}."

        loss_per_lot = self.mt5.order_calc_profit(
            order_type, self.config.symbol, 1.0, entry, stop
        )
        if loss_per_lot is None or float(loss_per_lot) >= 0:
            raise RuntimeError(
                f"Could not calculate stop-loss risk in account currency: {self.mt5.last_error()}"
            )
        risk_cash = float(account.equity) * self.config.risk_per_trade
        volume = volume_for_risk(
            risk_cash,
            abs(float(loss_per_lot)),
            float(symbol.volume_min),
            float(symbol.volume_max),
            float(symbol.volume_step),
        )
        request = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": self.config.symbol,
            "volume": volume,
            "type": order_type,
            "price": entry,
            "sl": stop,
            "tp": take_profit,
            "deviation": 20,
            "magic": self.config.magic,
            "comment": "Musa EMA",
            "type_time": self.mt5.ORDER_TIME_GTC,
            "type_filling": self._filling_mode(symbol),
        }
        result = self._checked_send(request)
        return (
            f"{direction.upper()} {self.config.symbol}: requested {volume:g} lots, "
            f"filled {float(result.volume):g} lots, "
            f"SL {stop:g}, TP {take_profit:g}, signal bar {bar_time}; "
            f"broker retcode {result.retcode}."
        )

    def close_positions(self) -> str:
        account = self._account()
        self._check_trading_enabled(account)
        positions = [
            position
            for position in self._positions()
            if int(position.magic) == self.config.magic
        ]
        if not positions:
            return "No Musa-tagged positions are open."
        results: list[str] = []
        for position in positions:
            tick = self.mt5.symbol_info_tick(position.symbol)
            if tick is None:
                raise RuntimeError(
                    f"Could not get a quote to close ticket {position.ticket}: "
                    f"{self.mt5.last_error()}"
                )
            is_buy = position.type == self.mt5.POSITION_TYPE_BUY
            close_type = (
                self.mt5.ORDER_TYPE_SELL if is_buy else self.mt5.ORDER_TYPE_BUY
            )
            price = float(tick.bid if is_buy else tick.ask)
            symbol = self.mt5.symbol_info(position.symbol)
            if symbol is None:
                raise RuntimeError(f"Symbol information unavailable for {position.symbol}.")
            request = {
                "action": self.mt5.TRADE_ACTION_DEAL,
                "symbol": position.symbol,
                "position": int(position.ticket),
                "volume": float(position.volume),
                "type": close_type,
                "price": price,
                "deviation": 20,
                "magic": self.config.magic,
                "comment": "Musa close",
                "type_time": self.mt5.ORDER_TIME_GTC,
                "type_filling": self._filling_mode(symbol),
            }
            result = self._checked_send(request)
            results.append(
                f"ticket {position.ticket}: filled {float(result.volume):g} lots, "
                f"retcode {result.retcode}"
            )
        return "Close requests sent for Musa positions: " + "; ".join(results)

    def _account(self) -> Any:
        account = self.mt5.account_info()
        if account is None:
            raise RuntimeError(f"Not connected to an MT5 account: {self.mt5.last_error()}")
        return account

    def _positions(self) -> tuple[Any, ...]:
        positions = self.mt5.positions_get()
        if positions is None:
            raise RuntimeError(f"Could not read open positions: {self.mt5.last_error()}")
        return tuple(positions)

    def _check_trading_enabled(self, account: Any) -> None:
        terminal = self.mt5.terminal_info()
        if terminal is None:
            raise RuntimeError(f"Could not read terminal status: {self.mt5.last_error()}")
        if not getattr(account, "trade_allowed", True) or not getattr(
            account, "trade_expert", True
        ):
            raise RuntimeError("Trading is disabled for this account in MetaTrader.")
        if not getattr(terminal, "trade_allowed", True) or getattr(
            terminal, "tradeapi_disabled", False
        ):
            raise RuntimeError("Enable algorithmic trading in the MetaTrader terminal.")

    def _filling_mode(self, symbol: Any) -> int:
        flags = int(symbol.filling_mode)
        if flags & int(getattr(self.mt5, "SYMBOL_FILLING_IOC", 2)):
            return self.mt5.ORDER_FILLING_IOC
        if flags & int(getattr(self.mt5, "SYMBOL_FILLING_FOK", 1)):
            return self.mt5.ORDER_FILLING_FOK
        return self.mt5.ORDER_FILLING_RETURN

    def _checked_send(self, request: dict[str, Any]) -> Any:
        check = self.mt5.order_check(request)
        if check is None:
            raise RuntimeError(f"Broker pre-check failed: {self.mt5.last_error()}")
        allowed_check_codes = {0, self.mt5.TRADE_RETCODE_DONE}
        if int(check.retcode) not in allowed_check_codes:
            raise RuntimeError(
                f"Broker rejected order pre-check ({check.retcode}): {check.comment}"
            )
        result = self.mt5.order_send(request)
        if result is None:
            raise RuntimeError(f"Order submission failed: {self.mt5.last_error()}")
        accepted_codes = {
            self.mt5.TRADE_RETCODE_DONE,
            getattr(self.mt5, "TRADE_RETCODE_DONE_PARTIAL", -1),
        }
        if int(result.retcode) not in accepted_codes:
            raise RuntimeError(
                f"Broker rejected order ({result.retcode}): {result.comment}"
            )
        return result
