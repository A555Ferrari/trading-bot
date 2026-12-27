"""Kurzfrist-Suche (1h, Perp Long+Short, Hebel 2x) mit Bot-Engine inkl. Gebuehren/Slippage.
Familien: kurzer Donchian-Ausbruch, Momentum-Spitze (k*ATR) mit festem TP/SL, Volatilitaets-Squeeze-Ausbruch;
je mit/ohne Regime-Filter (SMA 600h). TRAIN 2018-2022 rankt, TEST 2023+ ungesehen.
python -m bot.research_short --dir ~/bt --risk 2.0"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import statistics
import time

from . import backtest as B
from . import strategy as S
from .research_search import cagr, smaf
from .risk import RiskConfig


def load(d):
    c = {}
    for s in ("BTCUSDT", "ETHUSDT"):
        v = json.load(open(os.path.join(d, f"bn_{s}_1h.json")))
        c[s] = [x[:5] + [0.0] for x in v[:-1]]
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.expanduser("~/bt"))
    ap.add_argument("--risk", type=float, default=2.0)
    ap.add_argument("--top", type=int, default=12)
    ap.add_argument("--slip", type=float, default=0.0002)
    a = ap.parse_args()

    ts, X, _ = B.prepare(load(a.dir), None, 3_600_000)
    n = len(ts)
    syms = list(X)
    costs = B.Costs(0.001, 0.00055, a.slip)
    rc = RiskConfig(risk_per_trade_pct=a.risk, max_open_positions=2, allow_correlated_double=True,
                    daily_loss_limit_pct=90.0, max_drawdown_pct=90.0, max_leverage=2.0)
    fund = {s: [0.0000125] * n for s in syms}
    split = next(i for i, t in enumerate(ts) if time.gmtime(t / 1000).tm_year >= 2023)
    w0 = B.WARMUP + 700
    bars_y = 24 * 365.25
    print(f"{n} Kerzen 1h {time.strftime('%Y-%m', time.gmtime(ts[0]/1000))}..{time.strftime('%Y-%m', time.gmtime(ts[-1]/1000))} "
          f"TEST ab {time.strftime('%Y-%m', time.gmtime(ts[split]/1000))}  Risiko {a.risk}%  Slippage {a.slip*100:.3f}%")

    C = {s: X[s]["c"] for s in syms}
    cache = {}

    def band(s, k, fn):
        key = (s, k, fn.__name__)
        if key not in cache:
            c = C[s]
            cache[key] = [fn(c[i - k:i]) if i >= k else math.nan for i in range(len(c))]
        return cache[key]

    hi = lambda s, k: band(s, k, max)
    lo = lambda s, k: band(s, k, min)
    reg = {s: smaf(C[s], 600) for s in syms}

    def regime_ok(s, i, side):
        m = reg[s][i]
        if m != m:
            return False
        return (C[s][i] > m) if side == "long" else (C[s][i] < m)

    def make(kind, par, filt):
        if kind == "donchian":
            ni, no = par

            def sig(s, i):
                c = C[s][i]
                side = "long" if c > hi(s, ni)[i] else ("short" if c < lo(s, ni)[i] else None)
                return side if side and (not filt or regime_ok(s, i, side)) else None

            def ex(s, i, side):
                c = C[s][i]
                return c < lo(s, no)[i] if side == "long" else c > hi(s, no)[i]
        elif kind == "burst":
            k, m = par

            def sig(s, i):
                if i < k:
                    return None
                r, at = C[s][i] - C[s][i - k], X[s]["atr"][i]
                if at != at:
                    return None
                side = "long" if r > m * at else ("short" if r < -m * at else None)
                return side if side and (not filt or regime_ok(s, i, side)) else None

            ex = None
        else:  # squeeze
            (ni,) = par

            def sig(s, i):
                ap_, lo_ = X[s]["atr_pct"][i], X[s]["vol_lo"][i]
                if ap_ != ap_ or lo_ != lo_ or ap_ > lo_:
                    return None
                c = C[s][i]
                side = "long" if c > hi(s, ni)[i] else ("short" if c < lo(s, ni)[i] else None)
                return side if side and (not filt or regime_ok(s, i, side)) else None

            def ex(s, i, side):
                return False
        return sig, ex

    cfgs = []
    for filt in (False, True):
        for ni, no in itertools.product((12, 24, 48, 96), (6, 12, 24)):
            if no < ni:
                for sl in (1.5, 2.0, 3.0):
                    cfgs.append(("donchian", (ni, no), filt, sl, 0.0, True))
        for k, m in itertools.product((3, 6), (2.0, 3.0)):
            for sl, rr in itertools.product((1.5, 2.0), (1.5, 2.0, 3.0)):
                cfgs.append(("burst", (k, m), filt, sl, rr, False))
        for ni in (12, 24, 48):
            for sl, rr in itertools.product((1.5, 2.0), (2.0, 3.0)):
                cfgs.append(("squeeze", (ni,), filt, sl, rr, False))

    def run(sig, ex, sl, rr, trail, s0, e0):
        p = S.Params(name="x", sl_atr=sl, rr=rr, vol_filter=False, trail=trail)
        if ex is None:
            ex = lambda s, i, side: False
        r = B.simulate(ts, X, fund, p, "perp", s0, e0, 500.0, rc, costs, None, sig, ex)
        return B.metrics(r["trades"], r["curve"], 500.0, 24)

    rows = []
    t0 = time.time()
    for kind, par, filt, sl, rr, trail in cfgs:
        if time.time() - t0 > 150:
            print("Zeitlimit - Rest uebersprungen")
            break
        sig, ex = make(kind, par, filt)
        tr = run(sig, ex, sl, rr, trail, w0, split)
        te = run(sig, ex, sl, rr, trail, split, n)
        rows.append({"name": f"{kind}{par}{'+Regime' if filt else ''} SL{sl}" + (f" RR{rr}" if rr else ""),
                     "kind": kind, "tr": tr, "te": te,
                     "tr_c": cagr(tr["ret"], split - w0, bars_y), "te_c": cagr(te["ret"], n - split, bars_y)})
    print(f"{len(rows)}/{len(cfgs)} Konfigurationen in {time.time()-t0:.0f}s")

    def score(m, c):
        return c / max(m["max_dd"], 0.05) if m["n"] >= 100 else -9

    fmt = lambda m, c: f"{c*100:+7.1f}%/J DD{m['max_dd']*100:4.0f}% PF{m['pf']:4.2f} n{m['n']:5d}"
    rows.sort(key=lambda r: -score(r["tr"], r["tr_c"]))
    print(f"\nTOP {a.top} nach TRAIN -> TEST (ungesehen):")
    for r in rows[:a.top]:
        print(f"{r['name']:38s}| {fmt(r['tr'], r['tr_c'])} | {fmt(r['te'], r['te_c'])}")
    top = rows[:a.top]
    print(f"\nTop {a.top}: {sum(1 for r in top if r['te_c'] > 0)} im TEST im Plus, Median TEST {statistics.median(r['te_c'] for r in top)*100:+.1f}%/J")
    print(f"Alle {len(rows)}: {sum(1 for r in rows if r['te_c'] > 0)} im TEST im Plus, Median {statistics.median(r['te_c'] for r in rows)*100:+.1f}%/J, "
          f"{sum(1 for r in rows if r['tr_c'] > 0)} im TRAIN im Plus")
    for k in ("donchian", "burst", "squeeze"):
        v = [r for r in rows if r["kind"] == k]
        if v:
            print(f"  {k:9s} TRAIN-Median {statistics.median(r['tr_c'] for r in v)*100:+6.1f}%/J  TEST-Median {statistics.median(r['te_c'] for r in v)*100:+6.1f}%/J  ({sum(1 for r in v if r['te_c']>0)}/{len(v)} TEST im Plus)")
    print("\nBeste 5 nach TEST (Bias!):")
    for r in sorted(rows, key=lambda r: -r["te_c"])[:5]:
        print(f"{r['name']:38s}| {fmt(r['tr'], r['tr_c'])} | {fmt(r['te'], r['te_c'])}")
    json.dump(rows, open(os.path.join(a.dir, f"short_r{a.risk}.json"), "w"))


if __name__ == "__main__":
    main()
