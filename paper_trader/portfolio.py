"""Virtuelles Portfolio: Cash, Positionen, Trade-Historie, Equity-Kurve.

Reines Spot-Modell: eine Position kostet immer nur, was an Cash vorhanden ist.
Es gibt keinen Mechanismus, der Cash unter 0 bringen könnte.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Dict, List, Optional

from risk import is_emergency_stop, position_size


@dataclass
class Position:
    asset: str
    quantity: float
    entry_price: float
    stop_loss: float
    take_profit: float
    highest_price: float = 0.0  # für Trailing-Stop; wird bei buy() auf entry_price gesetzt
    tranches_added: int = 0  # für Pyramiding; Anzahl Zusatz-Tranchen bei dieser Position


@dataclass
class Trade:
    timestamp: str
    asset: str
    side: str  # BUY oder SELL
    quantity: float
    price: float
    cash_after: float
    reason: str


@dataclass
class PortfolioState:
    cash: float
    positions: Dict[str, Position] = field(default_factory=dict)
    trades: List[Trade] = field(default_factory=list)
    equity_curve: List[Dict] = field(default_factory=list)
    halted: bool = False


class Portfolio:
    def __init__(self, state_file: str, start_cash: float):
        self.state_file = state_file
        self.start_cash = start_cash
        self.state = self._load_or_init()

    def _load_or_init(self) -> PortfolioState:
        if os.path.exists(self.state_file):
            with open(self.state_file, "r") as f:
                raw = json.load(f)
            positions = {}
            for k, v in raw.get("positions", {}).items():
                v = dict(v)
                v.setdefault("highest_price", v["entry_price"])
                v.setdefault("tranches_added", 0)
                positions[k] = Position(**v)
            trades = [Trade(**t) for t in raw.get("trades", [])]
            return PortfolioState(
                cash=raw["cash"],
                positions=positions,
                trades=trades,
                equity_curve=raw.get("equity_curve", []),
                halted=raw.get("halted", False),
            )
        return PortfolioState(cash=self.start_cash)

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
        raw = {
            "cash": self.state.cash,
            "positions": {k: asdict(v) for k, v in self.state.positions.items()},
            "trades": [asdict(t) for t in self.state.trades],
            "equity_curve": self.state.equity_curve,
            "halted": self.state.halted,
        }
        with open(self.state_file, "w") as f:
            json.dump(raw, f, indent=2)

    def equity(self, current_prices: Dict[str, float]) -> float:
        total = self.state.cash
        for asset, pos in self.state.positions.items():
            price = current_prices.get(asset, pos.entry_price)
            total += pos.quantity * price
        return total

    def can_trade(self) -> bool:
        return not self.state.halted

    def buy(self, asset: str, price: float, spend: float,
            stop_loss_pct: float, take_profit_pct: float, reason: str) -> Optional[Trade]:
        if asset in self.state.positions:
            return None  # schon investiert, kein Nachkaufen/Verdoppeln
        if not self.can_trade():
            return None

        if spend <= 0 or spend > self.state.cash:
            return None  # kann nie mehr ausgeben als vorhanden -> kein negatives Cash möglich

        quantity = spend / price
        self.state.cash -= spend
        self.state.positions[asset] = Position(
            asset=asset,
            quantity=quantity,
            entry_price=price,
            stop_loss=price * (1 - stop_loss_pct),
            take_profit=price * (1 + take_profit_pct),
            highest_price=price,
        )
        trade = Trade(
            timestamp=_now(),
            asset=asset,
            side="BUY",
            quantity=quantity,
            price=price,
            cash_after=self.state.cash,
            reason=reason,
        )
        self.state.trades.append(trade)
        return trade

    def sell(self, asset: str, price: float, reason: str) -> Optional[Trade]:
        pos = self.state.positions.get(asset)
        if not pos:
            return None

        proceeds = pos.quantity * price
        self.state.cash += proceeds
        del self.state.positions[asset]

        trade = Trade(
            timestamp=_now(),
            asset=asset,
            side="SELL",
            quantity=pos.quantity,
            price=price,
            cash_after=self.state.cash,
            reason=reason,
        )
        self.state.trades.append(trade)
        return trade

    def check_exits(self, current_prices: Dict[str, float],
                     trailing_activation_pct: float = 0.0,
                     trailing_stop_pct: float = 0.0) -> List[Trade]:
        """Prüft Stop-Loss/Take-Profit/Trailing-Stop für offene Positionen.

        Trailing-Stop-Logik: sobald eine Position um trailing_activation_pct
        im Plus steht, wird der wirksame Stop auf (bisheriges Hoch -
        trailing_stop_pct) nachgezogen - nie unter den festen stop_loss.
        Damit wird ein Teil des Zwischengewinns gesichert, statt beim
        reinen Crossover-Exit den ganzen Rückgang mitzunehmen.
        """
        exits = []
        for asset in list(self.state.positions.keys()):
            pos = self.state.positions[asset]
            price = current_prices.get(asset)
            if price is None:
                continue

            pos.highest_price = max(pos.highest_price, price)

            effective_stop = pos.stop_loss
            reason = "STOP_LOSS"
            if trailing_activation_pct > 0 and pos.highest_price >= pos.entry_price * (1 + trailing_activation_pct):
                trailing_level = pos.highest_price * (1 - trailing_stop_pct)
                if trailing_level > effective_stop:
                    effective_stop = trailing_level
                    reason = "TRAILING_STOP"

            if price <= effective_stop:
                exits.append(self.sell(asset, price, reason))
            elif price >= pos.take_profit:
                exits.append(self.sell(asset, price, "TAKE_PROFIT"))
        return [e for e in exits if e]

    def try_pyramid(self, asset: str, price: float, current_rsi: float,
                     activation_pct: float, max_tranches: int,
                     rsi_overbought: float, stop_loss_pct: float,
                     take_profit_pct: float, max_risk_per_trade: float) -> Optional[Trade]:
        """Legt bei einer bereits GEWINNENDEN Position nach (nicht bei Verlust -
        kein Martingale-Muster). Max. `max_tranches` Zusatz-Tranchen pro
        Position, jede zur vollen fixed-fractional Positionsgrösse gegen das
        aktuell verfügbare Cash. Backtest-validiert über zwei unabhängige
        Zeitfenster, siehe docs/analyse.md.
        """
        pos = self.state.positions.get(asset)
        if pos is None or pos.tranches_added >= max_tranches:
            return None
        if not self.can_trade():
            return None

        unrealized_pct = price / pos.entry_price - 1
        threshold = activation_pct * (pos.tranches_added + 1)
        if unrealized_pct < threshold or current_rsi >= rsi_overbought:
            return None

        add_spend = position_size(self.state.cash, max_risk_per_trade)
        if add_spend <= 0 or add_spend > self.state.cash:
            return None

        add_qty = add_spend / price
        total_qty = pos.quantity + add_qty
        new_avg_entry = (pos.quantity * pos.entry_price + add_qty * price) / total_qty
        self.state.cash -= add_spend
        pos.quantity = total_qty
        pos.entry_price = new_avg_entry
        pos.stop_loss = new_avg_entry * (1 - stop_loss_pct)
        pos.take_profit = new_avg_entry * (1 + take_profit_pct)
        pos.tranches_added += 1

        trade = Trade(
            timestamp=_now(), asset=asset, side="BUY", quantity=add_qty,
            price=price, cash_after=self.state.cash, reason="PYRAMID",
        )
        self.state.trades.append(trade)
        return trade

    def check_emergency_stop(self, current_prices: Dict[str, float],
                              min_equity_fraction: float) -> bool:
        current_equity = self.equity(current_prices)
        if is_emergency_stop(current_equity, self.start_cash, min_equity_fraction):
            self.state.halted = True
            return True
        return False

    def manual_stop_and_cashout(self, current_prices: Dict[str, float]) -> List[Trade]:
        """Verkauft alle offenen Positionen sofort und stoppt weiteren Handel.

        Da es sich um simuliertes Geld handelt, heisst "auszahlen" hier:
        alle Positionen in Cash umwandeln und den Endstand einfrieren.
        """
        closed = []
        for asset in list(self.state.positions.keys()):
            price = current_prices.get(asset)
            if price is None:
                price = self.state.positions[asset].entry_price
            trade = self.sell(asset, price, "MANUAL_CASHOUT")
            if trade:
                closed.append(trade)
        self.state.halted = True
        return closed

    def resume(self) -> None:
        """Hebt einen manuellen Stopp wieder auf (nicht den Notaus-Stopp)."""
        self.state.halted = False

    def record_equity_point(self, current_prices: Dict[str, float]) -> None:
        self.state.equity_curve.append(
            {"timestamp": _now(), "equity": self.equity(current_prices)}
        )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
