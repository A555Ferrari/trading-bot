"""Gemeinsame Kennzahlen-Berechnung für Live-Report und Backtest."""

from __future__ import annotations

from typing import List


def max_drawdown(equity_curve: List[dict]) -> float:
    if not equity_curve:
        return 0.0
    peak = equity_curve[0]["equity"]
    worst = 0.0
    for point in equity_curve:
        peak = max(peak, point["equity"])
        drawdown = (peak - point["equity"]) / peak if peak > 0 else 0
        worst = max(worst, drawdown)
    return worst


def total_fees_paid(trades: List, fee_pct: float) -> float:
    """Simulierte Gebühren, die bei echtem Handel angefallen wären.

    Verändert die eigentliche Simulation nicht - reine Anzeige-Kennzahl,
    um zu sehen, wie viel eine Strategie nach realistischen Kosten noch
    wert wäre (bei 10 CHF Kapital können Gebühren einen grossen Teil des
    Gewinns auffressen).
    """
    return sum(t.quantity * t.price * fee_pct for t in trades)


def _weighted_avg_cost_by_asset(trades: List) -> List[tuple]:
    """Läuft durch die Trade-Historie und liefert je abgeschlossenem
    Round-Trip (mengengewichteter Ø-Einstieg inkl. aller BUY/PYRAMID-
    Tranchen, gefolgt vom finalen SELL) ein (buy_avg_price, sell_price)-Paar.

    Wichtig: eine Position kann MEHRERE BUY-Trades haben (Basis-Kauf +
    Pyramid-Nachkäufe), bevor sie verkauft wird - alle müssen
    mengengewichtet in den Einstiegspreis einfliessen, sonst verzerrt der
    letzte (teurere) Pyramid-Kauf die Statistik.
    """
    open_cost = {}   # asset -> total_cost (quantity * price, summiert)
    open_qty = {}    # asset -> total_quantity
    pairs = []
    for t in trades:
        if t.side == "BUY":
            open_cost[t.asset] = open_cost.get(t.asset, 0.0) + t.quantity * t.price
            open_qty[t.asset] = open_qty.get(t.asset, 0.0) + t.quantity
        elif t.side == "SELL" and t.asset in open_qty and open_qty[t.asset] > 0:
            avg_buy_price = open_cost[t.asset] / open_qty[t.asset]
            pairs.append((avg_buy_price, t.price))
            del open_cost[t.asset]
            del open_qty[t.asset]
    return pairs


def closed_trade_returns_pct(trades: List) -> List[float]:
    """Prozentualer Gewinn/Verlust jedes abgeschlossenen Round-Trip-Trades
    (alle BUY/PYRAMID-Tranchen mengengewichtet, gefolgt vom SELL desselben
    Assets). Offene Positionen zählen nicht."""
    return [(sell / buy - 1) * 100 for buy, sell in _weighted_avg_cost_by_asset(trades)]


def win_rate(trades: List) -> float:
    pairs = _weighted_avg_cost_by_asset(trades)
    if not pairs:
        return 0.0
    wins = sum(1 for buy, sell in pairs if sell > buy)
    return wins / len(pairs)
