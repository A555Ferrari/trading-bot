"""Risiko-Policy: reine, testbare Funktionen ohne I/O.

Kernprinzip: Positionsgrösse hängt NUR vom aktuellen Kapitalstand ab,
NIE von vorherigen Gewinnen/Verlusten (kein Martingale).
"""

from __future__ import annotations


def position_size(current_cash: float, max_risk_per_trade: float) -> float:
    """Fixed-Fractional Sizing: fester Anteil des aktuell verfügbaren Cash.

    Da current_cash nie negativ sein kann (siehe Portfolio.buy), ist auch
    das Ergebnis hier nie negativ -> keine Schulden möglich.
    """
    if current_cash <= 0 or max_risk_per_trade <= 0:
        return 0.0
    return current_cash * max_risk_per_trade


def is_emergency_stop(current_equity: float, start_equity: float,
                       min_equity_fraction: float) -> bool:
    """Notaus: Handel stoppen, wenn das Kapital zu weit gefallen ist."""
    return current_equity < start_equity * min_equity_fraction
