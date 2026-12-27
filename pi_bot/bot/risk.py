"""Risikomanagement: Positionsgroesse, Tages-Limit, Drawdown-Kill-Switch, Korrelationsregel.

Wird von Backtest UND Live-Bot identisch benutzt - damit das, was im Backtest getestet wurde,
dasselbe Regelwerk ist wie live.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field


def floor_to_step(qty: float, step: float | None) -> float:
    if not step or step <= 0:
        return qty
    return math.floor(qty / step + 1e-12) * step


def position_size(equity: float, entry: float, stop: float, risk_pct: float, max_notional: float,
                  fee_rate: float, slippage: float, qty_step: float | None = None,
                  min_notional: float = 0.0) -> float:
    """Menge so, dass der Verlust bei Stop-Out (inkl. Gebuehren + Slippage) <= risk_pct % vom Konto ist.

    Verlust pro Einheit = |Einstieg - Stop| + Gebuehr/Slippage auf Einstieg und Ausstieg.
    Gedeckelt durch max_notional (Hebel-/Kassenlimit). Gibt 0 zurueck, wenn unter Mindestgroesse.
    """
    if equity <= 0 or entry <= 0 or stop <= 0:
        return 0.0
    per_unit = abs(entry - stop) + (entry + stop) * (fee_rate + slippage)
    if per_unit <= 0:
        return 0.0
    qty = (equity * risk_pct / 100.0) / per_unit
    qty = min(qty, max_notional / entry)
    qty = floor_to_step(qty, qty_step)
    if qty * entry < min_notional:
        return 0.0
    return max(qty, 0.0)


@dataclass
class RiskConfig:
    risk_per_trade_pct: float = 1.0
    max_open_positions: int = 2
    allow_correlated_double: bool = False
    daily_loss_limit_pct: float = 3.0
    max_drawdown_pct: float = 15.0
    max_leverage: float = 1.0
    max_spread_pct: float = 0.10


@dataclass
class RiskManager:
    cfg: RiskConfig
    start_equity: float
    peak_equity: float = 0.0
    day: str = ""
    day_start_equity: float = 0.0
    paused_day: str = ""
    killed: bool = False
    events: list = field(default_factory=list)

    def __post_init__(self):
        if self.peak_equity <= 0:
            self.peak_equity = self.start_equity
        if self.day_start_equity <= 0:
            self.day_start_equity = self.start_equity

    @staticmethod
    def _day(ts_ms: int) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(ts_ms / 1000))

    def update(self, ts_ms: int, equity: float) -> list:
        """Mit dem aktuellen Konto-Stand aufrufen (Mark-to-Market). Gibt neue Ereignisse zurueck."""
        new = []
        d = self._day(ts_ms)
        if d != self.day:
            self.day = d
            self.day_start_equity = equity
        self.peak_equity = max(self.peak_equity, equity)
        if (not self.killed and equity <= self.peak_equity * (1 - self.cfg.max_drawdown_pct / 100.0)):
            self.killed = True
            new.append("KILL_SWITCH")
        if (self.paused_day != self.day and not self.killed
                and equity <= self.day_start_equity * (1 - self.cfg.daily_loss_limit_pct / 100.0)):
            self.paused_day = self.day
            new.append("DAILY_LIMIT")
        self.events += new
        return new

    def blocked(self):
        if self.killed:
            return True, "kill-switch (max. drawdown)"
        if self.paused_day and self.paused_day == self.day:
            return True, "tages-verlustlimit erreicht"
        return False, ""

    def can_open(self, symbol: str, side: str, open_positions: dict, market: str):
        """open_positions: {symbol: side}."""
        b, why = self.blocked()
        if b:
            return False, why
        if market == "spot" and side == "short":
            return False, "spot: kein short"
        if symbol in open_positions:
            return False, "position in diesem coin schon offen"
        if len(open_positions) >= self.cfg.max_open_positions:
            return False, "max. offene positionen"
        if not self.cfg.allow_correlated_double and any(s == side for s in open_positions.values()):
            return False, "korrelierte doppel-position (btc/eth gleiche richtung)"
        return True, ""

    def max_notional_per_position(self, equity: float) -> float:
        lev = 1.0 if self.cfg.max_leverage < 1 else self.cfg.max_leverage
        return equity * lev / max(1, self.cfg.max_open_positions)

    def to_state(self) -> dict:
        return {"peak_equity": self.peak_equity, "day": self.day, "day_start_equity": self.day_start_equity,
                "paused_day": self.paused_day, "killed": self.killed}

    @classmethod
    def from_state(cls, cfg: RiskConfig, start_equity: float, st: dict) -> "RiskManager":
        rm = cls(cfg, start_equity, peak_equity=st.get("peak_equity", 0.0), day=st.get("day", ""),
                 day_start_equity=st.get("day_start_equity", 0.0), paused_day=st.get("paused_day", ""),
                 killed=bool(st.get("killed", False)))
        return rm
