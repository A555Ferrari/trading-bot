"""Breite Strategiesuche mit der Bot-Engine (Kosten, Slippage, Stops wie im Bot).

Daten: Binance BTC/ETH 4h ab 2017 (Datei bn_<SYM>_4h.json). Aufteilung:
  TRAIN 2017-09 .. 2022-12   -> hier wird gerankt
  TEST  2023-01 .. heute      -> hier zaehlt es (nie zum Ranking benutzt)
Gezeigt wird auch, wie viele der Top-Kandidaten im TEST noch Gewinn machen.

python -m bot.research_search --dir ~/bt [--perp]"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import statistics
import time

from . import backtest as B
from . import indicators as ind
from . import strategy as S
from .risk import RiskConfig

BARS_Y = 6 * 365.25


def load(d):
    c = {}
    for s in ("BTCUSDT", "ETHUSDT"):
        v = json.load(open(os.path.join(d, f"bn_{s}_4h.json")))
        c[s] = [x[:5] + [0.0] for x in v[:-1]]  # letzte (evtl. unfertige) Kerze weg
    return c


def smaf(v, n):
    out, s = [math.nan] * len(v), 0.0
    for i, x in enumerate(v):
        s += x
        if i >= n:
            s -= v[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def cagr(r, bars, bars_y=BARS_Y):
    yrs = bars / bars_y
    return (1 + r) ** (1 / yrs) - 1 if r > -1 and yrs > 0 else -1.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.expanduser("~/bt"))
    ap.add_argument("--perp", action="store_true", help="Long+Short, Hebel 2x, Funding pauschal 0.01%%/8h")
    ap.add_argument("--risk", type=float, default=1.0)
    ap.add_argument("--top", type=int, default=12)
    a = ap.parse_args()

    ts, X, _ = B.prepare(load(a.dir), None, 4 * 3_600_000)
    n = len(ts)
    syms = list(X)
    market = "perp" if a.perp else "spot"
    costs = B.Costs(0.001, 0.00055, 0.0002)
    rc = RiskConfig(risk_per_trade_pct=a.risk, max_open_positions=2, allow_correlated_double=True,
                    daily_loss_limit_pct=90.0, max_drawdown_pct=90.0, max_leverage=2.0 if a.perp else 1.0)
    fund = {s: [0.00005] * n for s in syms} if a.perp else None
    split = next(i for i, t in enumerate(ts) if time.gmtime(t / 1000).tm_year >= 2023)
    w0 = B.WARMUP + 1300
    print(f"{n} Kerzen {time.strftime('%Y-%m', time.gmtime(ts[0]/1000))}..{time.strftime('%Y-%m', time.gmtime(ts[-1]/1000))}"
          f"  TRAIN bis {time.strftime('%Y-%m', time.gmtime(ts[split]/1000))}  Markt {market}  Risiko {a.risk}%")

    C = {s: X[s]["c"] for s in syms}
    HH, LL = {}, {}

    def hi(s, k):
        if (s, k) not in HH:
            c = C[s]
            HH[(s, k)] = [max(c[i - k:i]) if i >= k else math.nan for i in range(len(c))]
        return HH[(s, k)]

    def lo(s, k):
        if (s, k) not in LL:
            c = C[s]
            LL[(s, k)] = [min(c[i - k:i]) if i >= k else math.nan for i in range(len(c))]
        return LL[(s, k)]

    SM = {}

    def sm(s, k):
        if (s, k) not in SM:
            SM[(s, k)] = smaf(C[s], k)
        return SM[(s, k)]

    cfgs = []
    for ni, no in itertools.product((20, 40, 60, 90, 120, 180, 240), (10, 20, 30, 60, 90)):
        if no < ni:
            cfgs.append(("donchian", (ni, no)))
    for f, sl in itertools.product((10, 20, 50, 100), (50, 100, 200, 400)):
        if f < sl:
            cfgs.append(("sma_cross", (f, sl)))
    for m in (60, 180, 360, 540):
        cfgs.append(("momentum", (m,)))
    stops = (2.0, 3.0, 4.0, 6.0)

    def mk(kind, par):
        short = a.perp
        if kind == "donchian":
            ni, no = par

            def sig(s, i):
                c = C[s][i]
                if c > hi(s, ni)[i]:
                    return "long"
                if short and c < lo(s, ni)[i]:
                    return "short"
                return None

            def ex(s, i, side):
                c = C[s][i]
                return c < lo(s, no)[i] if side == "long" else c > hi(s, no)[i]
        elif kind == "sma_cross":
            f, sl = par

            def sig(s, i):
                x, y = sm(s, f)[i], sm(s, sl)[i]
                if x != x or y != y:
                    return None
                px, py = sm(s, f)[i - 1], sm(s, sl)[i - 1]
                if x > y and px <= py:
                    return "long"
                if short and x < y and px >= py:
                    return "short"
                return None

            def ex(s, i, side):
                x, y = sm(s, f)[i], sm(s, sl)[i]
                return (x < y) if side == "long" else (x > y)
        else:
            (m,) = par

            def sig(s, i):
                if i < m:
                    return None
                r, pr = C[s][i] / C[s][i - m] - 1, C[s][i - 1] / C[s][i - 1 - m] - 1
                if r > 0 and pr <= 0:
                    return "long"
                if short and r < 0 and pr >= 0:
                    return "short"
                return None

            def ex(s, i, side):
                if i < m:
                    return False
                r = C[s][i] / C[s][i - m] - 1
                return (r < 0) if side == "long" else (r > 0)
        return sig, ex

    def run(sig, ex, sl_atr, s0, e0):
        p = S.Params(name="x", sl_atr=sl_atr, rr=0.0, vol_filter=False, trail=True)
        r = B.simulate(ts, X, fund, p, market, s0, e0, 500.0, rc, costs, None, sig, ex)
        m = B.metrics(r["trades"], r["curve"], 500.0, 6)
        return m

    rows = []
    t0 = time.time()
    for kind, par in cfgs:
        sig, ex = mk(kind, par)
        for sl in stops:
            tr = run(sig, ex, sl, w0, split)
            te = run(sig, ex, sl, split, n)
            rows.append({"name": f"{kind}{par} SL{sl}", "tr": tr, "te": te,
                         "tr_c": cagr(tr["ret"], split - w0), "te_c": cagr(te["ret"], n - split)})
    print(f"{len(rows)} Konfigurationen in {time.time()-t0:.0f}s")

    def score(m, c):  # Rendite pro Drawdown, nur mit genug Trades
        return c / max(m["max_dd"], 0.05) if m["n"] >= 25 else -9

    rows.sort(key=lambda r: -score(r["tr"], r["tr_c"]))
    fmt = lambda m, c: f"{c*100:+6.1f}%/J DD{m['max_dd']*100:4.0f}% PF{m['pf']:4.2f} n{m['n']:3d}"
    print(f"\nTOP {a.top} nach TRAIN (Rendite/Drawdown) -> was passiert im TEST (ungesehen):")
    print(f"{'Strategie':30s} | {'TRAIN 2017-2022':36s} | TEST 2023-2026")
    for r in rows[:a.top]:
        print(f"{r['name']:30s} | {fmt(r['tr'], r['tr_c']):36s} | {fmt(r['te'], r['te_c'])}")

    top = rows[:a.top]
    pos = sum(1 for r in top if r["te_c"] > 0)
    allpos = sum(1 for r in rows if r["te_c"] > 0)
    med = statistics.median(r["te_c"] for r in rows)
    print(f"\nTop {a.top}: {pos} im TEST im Plus, Median TEST {statistics.median(r['te_c'] for r in top)*100:+.1f}%/J")
    print(f"Alle {len(rows)}: {allpos} im TEST im Plus ({allpos/len(rows)*100:.0f}%), Median {med*100:+.1f}%/J, "
          f"beste TEST {max(r['te_c'] for r in rows)*100:+.1f}%/J")
    # Beste insgesamt nach TEST (nur zur Orientierung - hier ist Auswahl-Bias maximal)
    print("\nBeste 5 nach TEST (Vorsicht: ausgewaehlt auf den Testdaten = Bias):")
    for r in sorted(rows, key=lambda r: -r["te_c"])[:5]:
        print(f"{r['name']:30s} | {fmt(r['tr'], r['tr_c']):36s} | {fmt(r['te'], r['te_c'])}")
    # Familienvergleich
    print("\nMedian TEST je Familie:")
    for k in ("donchian", "sma_cross", "momentum"):
        v = [r["te_c"] for r in rows if r["name"].startswith(k)]
        print(f"  {k:10s} {statistics.median(v)*100:+.1f}%/J  ({sum(1 for x in v if x > 0)}/{len(v)} im Plus)")
    json.dump(rows, open(os.path.join(a.dir, f"search_{market}_r{a.risk}.json"), "w"))


if __name__ == "__main__":
    main()
