"""Monte-Carlo: Reihenfolge der Trades mischen -> Verteilung des maximalen Drawdowns.

Eingabe sind die Rendite-Anteile je Trade (Gewinn/Verlust geteilt durch das Konto beim Einstieg).
Das zeigt, wie stark das Ergebnis vom Zufall der Reihenfolge abhaengt - es macht aus einer schlechten
Strategie keine gute und ersetzt keinen Out-of-Sample-Test.
"""
from __future__ import annotations

import random


def _max_dd(returns: list) -> float:
    eq = peak = 1.0
    mdd = 0.0
    for r in returns:
        eq *= 1.0 + r
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak
        if dd > mdd:
            mdd = dd
    return mdd


def monte_carlo(returns: list, n_sims: int = 5000, seed: int = 42, kill_dd: float = 0.15,
                ruin_dd: float = 0.50) -> dict:
    if len(returns) < 5:
        return {"n_trades": len(returns), "n_sims": 0, "dd_median": None, "dd_p95": None,
                "p_kill": None, "p_ruin": None, "valid": False}
    rng = random.Random(seed)
    work = list(returns)
    dds = []
    for _ in range(n_sims):
        rng.shuffle(work)
        dds.append(_max_dd(work))
    dds.sort()
    return {
        "n_trades": len(returns),
        "n_sims": n_sims,
        "dd_median": dds[len(dds) // 2],
        "dd_p95": dds[int(0.95 * (len(dds) - 1))],
        "p_kill": sum(1 for d in dds if d >= kill_dd) / len(dds),
        "p_ruin": sum(1 for d in dds if d >= ruin_dd) / len(dds),
        "valid": len(returns) >= 30,
    }
