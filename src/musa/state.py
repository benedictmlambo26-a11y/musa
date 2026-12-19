import json
import math
import os
from datetime import date
from pathlib import Path


class RiskStateStore:
    def __init__(self, path: Path):
        self.path = path

    def start_equity_for_day(self, utc_day: date, equity: float) -> float:
        if not math.isfinite(equity) or equity <= 0:
            raise ValueError("Account equity must be positive.")
        if self.path.exists():
            try:
                state = json.loads(self.path.read_text(encoding="utf-8"))
                stored_day = date.fromisoformat(state["utc_day"])
                stored_equity = float(state["start_equity"])
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise RuntimeError(
                    f"Risk state at {self.path} is invalid; refusing to trade."
                ) from exc
            if not math.isfinite(stored_equity) or stored_equity <= 0:
                raise RuntimeError(
                    f"Risk state at {self.path} has invalid equity; refusing to trade."
                )
            if stored_day == utc_day:
                return stored_equity
        self._write(utc_day, equity)
        return equity

    def _write(self, utc_day: date, equity: float) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(
                json.dumps(
                    {"utc_day": utc_day.isoformat(), "start_equity": equity},
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        except OSError as exc:
            raise RuntimeError(
                f"Could not persist risk state at {self.path}; refusing to trade."
            ) from exc
