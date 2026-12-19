import hashlib
import math
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BotConfig:
    symbol: str
    risk_per_trade: float
    max_daily_drawdown: float
    magic: int
    state_file: Path
    fast_ema: int = 12
    slow_ema: int = 26
    atr_period: int = 14
    atr_multiplier: float = 2.0
    reward_risk: float = 2.0
    poll_seconds: int = 15

    @classmethod
    def from_env(cls) -> "BotConfig":
        config = cls(
            symbol=os.environ.get("MUSA_SYMBOL", "EURUSD").strip(),
            risk_per_trade=float(os.environ.get("MUSA_RISK_PER_TRADE", "0.005")),
            max_daily_drawdown=float(
                os.environ.get("MUSA_MAX_DAILY_DRAWDOWN", "0.02")
            ),
            magic=int(os.environ.get("MUSA_MAGIC", "26001")),
            state_file=Path(
                os.environ.get(
                    "MUSA_STATE_FILE",
                    str(Path.home() / ".musa" / "risk-state.json"),
                )
            ).expanduser(),
            fast_ema=int(os.environ.get("MUSA_FAST_EMA", "12")),
            slow_ema=int(os.environ.get("MUSA_SLOW_EMA", "26")),
            atr_period=int(os.environ.get("MUSA_ATR_PERIOD", "14")),
            atr_multiplier=float(os.environ.get("MUSA_ATR_MULTIPLIER", "2")),
            reward_risk=float(os.environ.get("MUSA_REWARD_RISK", "2")),
            poll_seconds=int(os.environ.get("MUSA_POLL_SECONDS", "15")),
        )
        config.validate()
        return config

    def validate(self) -> None:
        if not self.symbol:
            raise ValueError("MUSA_SYMBOL must not be empty.")
        if not math.isfinite(self.risk_per_trade) or not (
            0 < self.risk_per_trade <= 0.005
        ):
            raise ValueError("MUSA_RISK_PER_TRADE must be greater than 0 and at most 0.005.")
        if not math.isfinite(self.max_daily_drawdown) or not (
            0 < self.max_daily_drawdown <= 0.02
        ):
            raise ValueError(
                "MUSA_MAX_DAILY_DRAWDOWN must be greater than 0 and at most 0.02."
            )
        if self.magic <= 0:
            raise ValueError("MUSA_MAGIC must be a positive integer.")
        if self.fast_ema < 1 or self.slow_ema <= self.fast_ema:
            raise ValueError("EMA periods must satisfy 1 <= fast EMA < slow EMA.")
        if (
            self.atr_period < 1
            or not math.isfinite(self.atr_multiplier)
            or self.atr_multiplier <= 0
            or not math.isfinite(self.reward_risk)
            or self.reward_risk <= 0
        ):
            raise ValueError("ATR period, ATR multiplier, and reward/risk must be positive.")
        if self.poll_seconds < 1:
            raise ValueError("Polling interval must be positive.")

    def state_file_for_account(self, login: int, server: str) -> Path:
        account_key = hashlib.sha256(
            f"{server}\0{login}".encode("utf-8")
        ).hexdigest()[:16]
        return self.state_file.with_name(f"{self.state_file.name}.{account_key}")
