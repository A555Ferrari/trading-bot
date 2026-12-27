"""Forschungsskript: (1) Zufalls-Baseline (taugt das Einstiegssignal ueberhaupt?),
(2) dynamisches Risiko (Drawdown-, Trend-, Volatilitaets-abhaengig) gegen festes 1 %.

Aufruf: python -m bot.research_dynamic --cache data/cache --capital 500
Nur Spot BTC/ETH 4h, Donchian 120/60, gleiche Kosten wie der Bot. Keine Optimierung:
wenige, vorab festgelegte Varianten (Anzahl wird im Ergebnis genannt)."""
from __future__ import annotations

import argparse
import random
import statistics
import time

from . import backtest as B
from . import data as D
from . import strategy as S
from .montecarlo import monte_carlo
from .risk import RiskConfig


def sma(vals, n):
    out, s = [None] * len(vals), 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="data/cache")
    ap.add_argument("--capital", type=float, default=500.0)
    ap.add_argument("--years", type=float, default=5.5)
    ap.add_argument("--runs", type=int, default=150)
    a = ap.parse_args()

    symbols = ["BTCUSDT", "ETHUSDT"]
    candles = {s: D.fetch_klines(s, "spot", "240", a.years, a.cache, refresh=False) for s in symbols}
    ts, X, fund = B.prepare(candles, None, D.INTERVAL_MS["240"])
    n = len(ts)
    p = S.DEFAULTS["donchian"]
    costs = B.Costs(0.001, 0.00055, 0.0002)
    rc = RiskConfig(risk_per_trade_pct=1.0, max_open_positions=2, allow_correlated_double=True,
                    daily_loss_limit_pct=90.0, max_drawdown_pct=90.0, max_leverage=1.0)
    ma = {s: sma(X[s]["c"], 1200) for s in symbols}                 # ~200 Tage
    atrp = {s: [(X[s]["atr"][i] / X[s]["c"][i]) if X[s]["atr"][i] else None for i in range(n)] for s in symbols}
    sym_of = {id(X[s]): s for s in symbols}

    def run(risk_fn=None, signal_fn=None, start=B.WARMUP, end=n):
        r = B.simulate(ts, X, None, p, "spot", start, end, a.capital, rc, costs, risk_fn, signal_fn)
        m = B.metrics(r["trades"], r["curve"], a.capital, 6)
        mc = monte_carlo([t["ret"] for t in r["trades"]])
        return m, mc

    # ---------------- 1) Zufalls-Baseline ----------------
    print(f"Daten: {n} Kerzen, {time.strftime('%Y-%m-%d', time.gmtime(ts[0]/1000))} bis "
          f"{time.strftime('%Y-%m-%d', time.gmtime(ts[-1]/1000))}")
    real, real_mc = run()
    print(f"\nECHT  Donchian 120/60: Trades {real['n']}  PF {real['pf']:.2f}  Rendite {real['ret']*100:+.1f}%  "
          f"MaxDD {real['max_dd']*100:.1f}%  Exp {real['exp_r']:+.2f}R")

    def rnd_signal(q, seed):
        rng = random.Random(seed)
        arr = {s: [rng.random() < q for _ in range(n)] for s in symbols}
        return lambda sym, i: "long" if arr[sym][i] else None

    q = 0.004
    tr = [run(signal_fn=rnd_signal(q, 1000 + k))[0]["n"] for k in range(5)]
    q *= real["n"] / max(1.0, statistics.fmean(tr))
    res = []
    for k in range(a.runs):
        m, _ = run(signal_fn=rnd_signal(q, k))
        res.append(m)
    pfs = sorted(m["pf"] for m in res)
    rets = sorted(m["ret"] for m in res)
    exps = sorted(m["exp_r"] for m in res)
    rank = lambda arr, v: sum(1 for x in arr if x < v) / len(arr) * 100
    print(f"ZUFALL ({a.runs} Laeufe, gleiche Ausstiege/Stops/Kosten, ~{statistics.fmean([m['n'] for m in res]):.0f} Trades):")
    print(f"  PF     Median {pfs[len(pfs)//2]:.2f}  5%-95%: {pfs[int(.05*len(pfs))]:.2f} .. {pfs[int(.95*len(pfs))]:.2f}")
    print(f"  Rendite Median {rets[len(rets)//2]*100:+.1f}%  5%-95%: {rets[int(.05*len(rets))]*100:+.1f}% .. {rets[int(.95*len(rets))]*100:+.1f}%")
    print(f"  Exp(R) Median {exps[len(exps)//2]:+.2f}  95%: {exps[int(.95*len(exps))]:+.2f}")
    print(f"  Echtes Signal schlaegt {rank(pfs, real['pf']):.0f}% der Zufallslaeufe (PF), {rank(rets, real['ret']):.0f}% (Rendite), "
          f"{rank(exps, real['exp_r']):.0f}% (Exp R)")

    # ---------------- 2) Dynamisches Risiko ----------------
    def f_dd(x, i, eq, peak):
        dd = 1 - eq / peak if peak > 0 else 0
        return 1.5 if dd < 0.02 else (1.0 if dd < 0.08 else 0.5)

    def f_trend(x, i, eq, peak):
        s = sym_of[id(x)]
        m_ = ma[s][i]
        if m_ is None:
            return 1.0
        if x["c"][i] < m_:
            return 0.5
        return 1.5 if x["c"][i] / m_ - 1 > 0.15 else 1.0

    def f_vol(x, i, eq, peak):
        s = sym_of[id(x)]
        lo = max(0, i - 500)
        w = [v for v in atrp[s][lo:i + 1] if v]
        if len(w) < 50 or atrp[s][i] is None:
            return 1.0
        med = statistics.median(w)
        return 0.5 if atrp[s][i] > 1.5 * med else 1.0

    def f_combo(x, i, eq, peak):
        return min(f_dd(x, i, eq, peak), f_vol(x, i, eq, peak)) if min(f_dd(x, i, eq, peak), f_vol(x, i, eq, peak)) < 1 \
            else f_dd(x, i, eq, peak)

    variants = [("fest 1 %", None), ("Drawdown-skaliert", f_dd), ("Trend-skaliert", f_trend),
                ("Volatilitaets-skaliert", f_vol), ("Drawdown+Vola", f_combo)]
    mid = B.WARMUP + (n - B.WARMUP) // 2
    print(f"\nDYNAMISCHES RISIKO ({len(variants)} Varianten, vorab festgelegt, nicht optimiert):")
    print(f"{'Variante':24s} {'Rend':>8s} {'MaxDD':>7s} {'PF':>5s} {'MC95DD':>7s} {'Trades':>6s} | {'1.Hälfte':>9s} {'2.Hälfte':>9s}")
    for name, fn in variants:
        m, mc = run(fn)
        m1, _ = run(fn, start=B.WARMUP, end=mid)
        m2, _ = run(fn, start=mid, end=n)
        print(f"{name:24s} {m['ret']*100:+7.1f}% {m['max_dd']*100:6.1f}% {m['pf']:5.2f} {mc['dd_p95']*100:6.1f}% {m['n']:6d} | "
              f"{m1['ret']*100:+8.1f}% {m2['ret']*100:+8.1f}%")


if __name__ == "__main__":
    main()
