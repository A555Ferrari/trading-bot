"""Signal-Logik: einfacher MA-Crossover mit RSI-Filter.

Reine Funktionen (keine I/O, keine Nebenwirkungen) -> leicht testbar.
"""

from __future__ import annotations

from typing import List, Literal

Signal = Literal["BUY", "SELL", "HOLD"]


def simple_moving_average(closes: List[float], period: int) -> float:
    if len(closes) < period:
        raise ValueError("Nicht genug Kursdaten für diesen Zeitraum")
    return sum(closes[-period:]) / period


def rsi(closes: List[float], period: int) -> float:
    if len(closes) < period + 1:
        raise ValueError("Nicht genug Kursdaten für RSI")

    gains = []
    losses = []
    for i in range(-period, 0):
        delta = closes[i] - closes[i - 1]
        if delta >= 0:
            gains.append(delta)
        else:
            losses.append(-delta)

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def generate_signal(
    closes: List[float],
    fast_period: int,
    slow_period: int,
    rsi_period: int,
    rsi_overbought: float,
    rsi_oversold: float,
) -> Signal:
    """MA-Crossover als einziger Trigger, RSI filtert nur neue Einstiege.

    BUY:  fast MA kreuzt über slow MA UND RSI nicht bereits überkauft
    SELL: fast MA kreuzt unter slow MA (Trendwechsel)

    Wichtig: RSI-Überkauft löst KEINEN Verkauf aus. Backtest zeigte, dass
    das in starken Trends Gewinne abwürgt (Verkauf mitten im Aufwärtstrend,
    nur weil RSI hoch ist). Gewinnbegrenzung/-schutz läuft stattdessen über
    Stop-Loss/Take-Profit (siehe risk.py/config.py), nicht über RSI.
    """
    if len(closes) < max(slow_period, rsi_period) + 2:
        return "HOLD"

    fast_now = simple_moving_average(closes, fast_period)
    slow_now = simple_moving_average(closes, slow_period)
    fast_prev = simple_moving_average(closes[:-1], fast_period)
    slow_prev = simple_moving_average(closes[:-1], slow_period)

    current_rsi = rsi(closes, rsi_period)

    crossed_up = fast_prev <= slow_prev and fast_now > slow_now
    crossed_down = fast_prev >= slow_prev and fast_now < slow_now

    if crossed_up and current_rsi < rsi_overbought:
        return "BUY"
    if crossed_down:
        return "SELL"

    return "HOLD"
