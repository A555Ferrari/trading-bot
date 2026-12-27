"""Backtest mit Gebuehren, Slippage, Funding, Walk-Forward und Monte-Carlo.

Aufruf:  python -m bot.backtest            (holt Daten von Bybit, testet alle Kombinationen)
         python -m bot.backtest --markets spot --strategies rsi_pullback

Ablauf-Regeln (identisch zum Live-Bot):
  * Signal nur auf geschlossener Kerze t-1, Einstieg zum Open der Kerze t (+ Slippage)
  * SL/TP innerhalb der Kerze; liegen beide in derselben Kerze, gilt der SL (konservativ)
  * Gap ueber den Stop -> Fuellung zum Open (schlechter als der Stop)
  * Funding (Perp) wird bei offenen Positionen abgerechnet
  * Walk-Forward: Parameter werden auf 12 Monaten gewaehlt, dann auf den naechsten 3 Monaten
    (Out-of-Sample) getestet; nur die OOS-Trades zaehlen fuer das Ergebnis.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import statistics
import time
from dataclasses import dataclass

from . import data as D
from . import strategy as S
from .montecarlo import monte_carlo
from .risk import RiskConfig, RiskManager, position_size

HOUR = 3_600_000
WARMUP = 700  # Kerzen fuer EMA200 + Volatilitaets-Perzentile


@dataclass
class Costs:
    fee_spot: float = 0.001      # Bybit Spot Taker (Standard-Tier)
    fee_perp: float = 0.00055    # Bybit USDT-Perp Taker
    slippage: float = 0.0002     # pro Ausfuehrung (BTC/ETH 1h, liquide)


# --------------------------------------------------------------------------------------
# Daten vorbereiten
# --------------------------------------------------------------------------------------

def prepare(candles_by_sym: dict, funding_by_sym: dict | None = None, interval_ms: int = HOUR):
    """Auf gemeinsame Zeitstempel kuerzen, Indikatoren je Symbol bauen."""
    common = None
    for cs in candles_by_sym.values():
        s = {c[0] for c in cs}
        common = s if common is None else common & s
    ts = sorted(common)
    X = {}
    for sym, cs in candles_by_sym.items():
        by_ts = {c[0]: c for c in cs}
        X[sym] = S.build_indicators([by_ts[t] for t in ts])
    fund = None
    if funding_by_sym:
        fund = {sym: D.funding_per_candle(ts, f, interval_ms) for sym, f in funding_by_sym.items()}
    return ts, X, fund


# --------------------------------------------------------------------------------------
# Simulation
# --------------------------------------------------------------------------------------

def simulate(ts, X, fund, p: S.Params, market: str, start: int, end: int, start_equity: float,
             rcfg: RiskConfig, costs: Costs, risk_fn=None, signal_fn=None, exit_fn=None) -> dict:
    symbols = list(X)
    peak_eq = start_equity
    fee = costs.fee_spot if market == "spot" else costs.fee_perp
    slip = costs.slippage
    allow_short = market == "perp"
    rm = RiskManager(rcfg, start_equity)
    eq_real = start_equity
    last_eq = start_equity
    pos: dict = {}
    trades: list = []
    curve: list = []
    killed = False

    def close(sym, t, price, reason):
        nonlocal eq_real
        ps = pos.pop(sym)
        sign = 1 if ps["side"] == "long" else -1
        gross = (price - ps["entry"]) * ps["qty"] * sign
        fee_exit = price * ps["qty"] * fee
        eq_real += gross - fee_exit
        pnl = gross - ps["fee_entry"] - fee_exit - ps["funding"]
        risk_amt = ps["qty"] * ps["dist"]
        trades.append({"sym": sym, "side": ps["side"], "entry_ts": ts[ps["entry_i"]], "exit_ts": ts[t],
                       "entry": ps["entry"], "exit": price, "qty": ps["qty"], "pnl": pnl,
                       "r": pnl / risk_amt if risk_amt else 0.0,
                       "ret": pnl / ps["eq_at_entry"] if ps["eq_at_entry"] else 0.0, "reason": reason})

    for t in range(start, end):
        rm.update(ts[t], last_eq)  # Tageswechsel erkennen, bevor neue Einstiege geprueft werden

        # a) Ausstieg durch Gegen-Signal (zum Open)
        for sym in list(pos):
            ps = pos[sym]
            if (exit_fn(sym, t - 1, ps["side"]) if exit_fn else S.exit_signal(X[sym], t - 1, p, ps["side"])):
                o = X[sym]["o"][t]
                close(sym, t, o * (1 - slip) if ps["side"] == "long" else o * (1 + slip), "CROSS")

        # b) Einstiege (Signal von Kerze t-1, Fuellung zum Open t)
        if not rm.blocked()[0]:
            for sym in symbols:
                if sym in pos:
                    continue
                side = signal_fn(sym, t - 1) if signal_fn else S.signal(X[sym], t - 1, p, allow_short)
                if not side:
                    continue
                if not rm.can_open(sym, side, {s: q["side"] for s, q in pos.items()}, market)[0]:
                    continue
                x = X[sym]
                o = x["o"][t]
                entry = o * (1 + slip) if side == "long" else o * (1 - slip)
                sl, tp, dist = S.stops(entry, x["atr"][t - 1], side, p)
                if dist <= 0 or sl <= 0:
                    continue
                risk_pct = risk_fn(X[sym], t - 1, last_eq, peak_eq) if risk_fn else rcfg.risk_per_trade_pct
                qty = position_size(last_eq, entry, sl, risk_pct,
                                    rm.max_notional_per_position(last_eq), fee, slip)
                if qty <= 0:
                    continue
                fee_e = entry * qty * fee
                eq_real -= fee_e
                pos[sym] = {"side": side, "qty": qty, "entry": entry, "sl": sl, "tp": tp, "dist": dist,
                            "entry_i": t, "fee_entry": fee_e, "funding": 0.0, "eq_at_entry": last_eq}

        # c) Funding (Perp) fuer Positionen, die schon vor dieser Kerze offen waren
        if fund and market == "perp":
            for sym, ps in pos.items():
                if ps["entry_i"] < t:
                    rate = fund[sym][t]
                    if rate:
                        pay = (1 if ps["side"] == "long" else -1) * rate * ps["qty"] * X[sym]["o"][t]
                        eq_real -= pay
                        ps["funding"] += pay

        # d) SL / TP innerhalb der Kerze (SL hat Vorrang)
        for sym in list(pos):
            ps = pos[sym]
            x = X[sym]
            o, h, l = x["o"][t], x["h"][t], x["l"][t]
            tp = ps["tp"]
            if ps["side"] == "long":
                if o <= ps["sl"]:
                    close(sym, t, o * (1 - slip), "SL")
                elif l <= ps["sl"]:
                    close(sym, t, ps["sl"] * (1 - slip), "SL")
                elif tp is not None and h >= tp:
                    close(sym, t, tp, "TP")
                elif p.trail:  # Stop nach Kerzenschluss nachziehen (nie nach unten)
                    ps["sl"] = max(ps["sl"], x["c"][t] - p.sl_atr * x["atr"][t])
            else:
                if o >= ps["sl"]:
                    close(sym, t, o * (1 + slip), "SL")
                elif h >= ps["sl"]:
                    close(sym, t, ps["sl"] * (1 + slip), "SL")
                elif tp is not None and l <= tp:
                    close(sym, t, tp, "TP")
                elif p.trail:
                    ps["sl"] = min(ps["sl"], x["c"][t] + p.sl_atr * x["atr"][t])

        # e) Konto bewerten
        unreal = sum(((X[s]["c"][t] - q["entry"]) * q["qty"]) * (1 if q["side"] == "long" else -1)
                     for s, q in pos.items())
        last_eq = eq_real + unreal
        peak_eq = max(peak_eq, last_eq)
        curve.append((ts[t], last_eq))
        if "KILL_SWITCH" in rm.update(ts[t], last_eq):
            for sym in list(pos):
                close(sym, t, X[sym]["c"][t], "KILL")
            last_eq = eq_real
            curve[-1] = (ts[t], last_eq)
            killed = True
            break

    for sym in list(pos):  # Fensterende: offene Positionen zum letzten Schlusskurs schliessen
        close(sym, min(end, len(ts)) - 1, X[sym]["c"][min(end, len(ts)) - 1], "END")
    if curve:
        curve[-1] = (curve[-1][0], eq_real)
    return {"trades": trades, "curve": curve, "final_equity": eq_real, "killed": killed,
            "events": list(rm.events)}


# --------------------------------------------------------------------------------------
# Kennzahlen
# --------------------------------------------------------------------------------------

def max_drawdown(curve: list) -> float:
    peak = 0.0
    mdd = 0.0
    for _, e in curve:
        peak = max(peak, e)
        if peak > 0:
            mdd = max(mdd, (peak - e) / peak)
    return mdd


def metrics(trades: list, curve: list, start_equity: float, bars_per_day: int = 24) -> dict:
    n = len(trades)
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [-t["pnl"] for t in trades if t["pnl"] <= 0]
    gw, gl = sum(wins), sum(losses)
    pf = (gw / gl) if gl > 0 else (float("inf") if gw > 0 else 0.0)
    daily = [curve[i][1] for i in range(0, len(curve), bars_per_day)]
    rets = [daily[i] / daily[i - 1] - 1 for i in range(1, len(daily)) if daily[i - 1] > 0]
    sharpe = (statistics.fmean(rets) / statistics.pstdev(rets) * math.sqrt(365)) if len(rets) > 10 and statistics.pstdev(rets) > 0 else 0.0
    end_eq = curve[-1][1] if curve else start_equity
    return {"n": n, "winrate": (len(wins) / n) if n else 0.0, "pf": pf,
            "exp_r": statistics.fmean([t["r"] for t in trades]) if n else 0.0,
            "sharpe": sharpe, "max_dd": max_drawdown(curve), "ret": end_eq / start_equity - 1,
            "fees_funding": 0.0}


# --------------------------------------------------------------------------------------
# Walk-Forward
# --------------------------------------------------------------------------------------

def grid(name: str):
    base = S.DEFAULTS[name]
    for sl, rr, vf in itertools.product([1.5, 2.0], [1.5, 2.0], [True, False]):
        yield base.with_(sl_atr=sl, rr=rr, vol_filter=vf)


def walk_forward(ts, X, fund, name: str, market: str, rcfg: RiskConfig, costs: Costs, start_equity: float,
                 is_len: int = 8760, oos_len: int = 2190, log=print) -> dict:
    n = len(ts)
    pos = WARMUP
    equity = start_equity
    all_trades, curve, windows = [], [], []
    while pos + is_len + oos_len <= n:
        is_s, is_e = pos, pos + is_len
        oos_s, oos_e = is_e, is_e + oos_len
        best, best_score = None, -1.0
        for prm in grid(name):
            r = simulate(ts, X, fund, prm, market, is_s, is_e, start_equity, rcfg, costs)
            m = metrics(r["trades"], r["curve"], start_equity)
            score = min(m["pf"], 5.0) if m["n"] >= 15 else -1.0
            if score > best_score:
                best, best_score = prm, score
        chosen = best if best is not None else S.DEFAULTS[name]
        r = simulate(ts, X, fund, chosen, market, oos_s, oos_e, equity, rcfg, costs)
        all_trades += r["trades"]
        curve += r["curve"]
        windows.append({"oos_from": time.strftime("%Y-%m-%d", time.gmtime(ts[oos_s] / 1000)),
                        "oos_to": time.strftime("%Y-%m-%d", time.gmtime(ts[oos_e - 1] / 1000)),
                        "params": f"sl={chosen.sl_atr} rr={chosen.rr} vol={chosen.vol_filter}"
                                  + ("" if best is not None else " (Default: IS zu wenige Trades)"),
                        "is_pf": None if best is None else round(best_score, 2),
                        "oos_trades": len(r["trades"]), "oos_ret": r["final_equity"] / equity - 1,
                        "kill": r["killed"]})
        equity = r["final_equity"]
        pos += oos_len
    m = metrics(all_trades, curve, start_equity)
    mc = monte_carlo([t["ret"] for t in all_trades])
    return {"metrics": m, "mc": mc, "windows": windows, "trades": all_trades, "curve": curve,
            "oos_start_idx": WARMUP + is_len, "oos_end_idx": pos}


def fixed_run(ts, X, fund, p: S.Params, market: str, rcfg: RiskConfig, costs: Costs, capital: float,
              bars_per_day: int) -> dict:
    """Feste Parameter ueber die ganze Historie (keine Optimierung, daher kein Walk-Forward noetig).
    ACHTUNG: Die Parameter stammen aus einer Kandidatensuche auf Binance-Daten -> das hier ist keine
    echte Out-of-Sample-Pruefung, sondern ein Gegencheck der Bot-Logik auf Bybit-Daten."""
    r = simulate(ts, X, fund, p, market, WARMUP, len(ts), capital, rcfg, costs)
    m = metrics(r["trades"], r["curve"], capital, bars_per_day)
    mc = monte_carlo([t["ret"] for t in r["trades"]])
    years: dict = {}
    prev = capital
    cur_y = None
    for t, e in r["curve"]:
        y = time.gmtime(t / 1000).tm_year
        if cur_y is None:
            cur_y = y
        if y != cur_y:
            years[cur_y] = e_prev / prev - 1
            prev, cur_y = e_prev, y
        e_prev = e
    years[cur_y] = e_prev / prev - 1
    return {"metrics": m, "mc": mc, "years": years, "trades": r["trades"], "curve": r["curve"],
            "killed": r["killed"], "events": r["events"]}


def buy_hold(ts, X, s: int, e: int) -> dict:
    rets = [X[sym]["c"][e - 1] / X[sym]["o"][s] - 1 for sym in X]
    eq = []
    for t in range(s, e):
        eq.append((ts[t], sum(X[sym]["c"][t] / X[sym]["o"][s] for sym in X) / len(X)))
    return {"ret": statistics.fmean(rets), "max_dd": max_drawdown(eq)}


def gate(m: dict, mc: dict) -> str:
    if not mc.get("valid"):
        return f"ZU WENIG TRADES ({m['n']} < 30) - keine belastbare Aussage"
    if m["pf"] > 1.3 and mc["dd_p95"] < 0.25:
        return "GO (nur weiter zu Paper/Testnet)"
    why = []
    if not m["pf"] > 1.3:
        why.append(f"Profit Factor {m['pf']:.2f} <= 1.3")
    if not mc["dd_p95"] < 0.25:
        why.append(f"MC-95%-DD {mc['dd_p95']*100:.0f}% >= 25%")
    return "NO-GO: " + ", ".join(why)


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------

def load_cfg(path: str = "config.yaml") -> dict:
    try:
        import yaml
        with open(path) as f:
            return yaml.safe_load(f)
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--years", type=float, default=3.25)
    ap.add_argument("--capital", type=float, default=None)
    ap.add_argument("--markets", default="spot,perp")
    ap.add_argument("--strategies", default="ema_cross,rsi_pullback")
    ap.add_argument("--cache", default="data/cache")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--no-refresh", action="store_true")
    ap.add_argument("--interval", default="60", help="Kerzenlaenge in Minuten: 60, 240")
    ap.add_argument("--fixed", action="store_true", help="feste Parameter, ganze Historie (z.B. fuer donchian)")
    a = ap.parse_args()

    cfg = load_cfg(a.config)
    symbols = cfg.get("symbols", ["BTCUSDT", "ETHUSDT"])
    capital = a.capital or cfg.get("capital_usdt", 55.0)
    rc = cfg.get("risk", {})
    cs = cfg.get("costs", {})
    costs = Costs(cs.get("taker_fee_spot", 0.001), cs.get("taker_fee_perp", 0.00055), cs.get("slippage", 0.0002))
    os.makedirs(a.out, exist_ok=True)

    results, lines = [], []
    for market in a.markets.split(","):
        category = "spot" if market == "spot" else "linear"
        print(f"\n== Daten {market} ==")
        candles = {s: D.fetch_klines(s, category, a.interval, a.years, a.cache, refresh=not a.no_refresh)
                   for s in symbols}
        funding = {s: D.fetch_funding(s, a.years, a.cache) for s in symbols} if market == "perp" else None
        ts, X, fund = prepare(candles, funding, D.INTERVAL_MS[a.interval])
        print(f"  {len(ts)} gemeinsame Kerzen, {time.strftime('%Y-%m-%d', time.gmtime(ts[0]/1000))} bis "
              f"{time.strftime('%Y-%m-%d', time.gmtime(ts[-1]/1000))}")
        rcfg = RiskConfig(risk_per_trade_pct=rc.get("risk_per_trade_pct", 1.0),
                          max_open_positions=rc.get("max_open_positions", 2),
                          allow_correlated_double=rc.get("allow_correlated_double", False),
                          daily_loss_limit_pct=rc.get("daily_loss_limit_pct", 3.0),
                          max_drawdown_pct=rc.get("max_drawdown_pct", 15.0),
                          max_leverage=1.0 if market == "spot" else min(2.0, rc.get("max_leverage_perp", 2.0)))
        if a.fixed:
            bpd = 1440 // int(a.interval)
            for name in a.strategies.split(","):
                p = S.DEFAULTS[name]
                for risk in (rc.get("risk_per_trade_pct", 1.0),):
                    rcf = RiskConfig(risk_per_trade_pct=risk, max_open_positions=rcfg.max_open_positions,
                                     allow_correlated_double=True, daily_loss_limit_pct=rcfg.daily_loss_limit_pct,
                                     max_drawdown_pct=rcfg.max_drawdown_pct, max_leverage=rcfg.max_leverage)
                    fr = fixed_run(ts, X, fund, p, market, rcf, costs, capital, bpd)
                    m, mc = fr["metrics"], fr["mc"]
                    bh = buy_hold(ts, X, WARMUP, len(ts))
                    g = gate(m, mc)
                    print(f"  {market}/{name} ({a.interval}min, Risiko {risk}%): Trades {m['n']}  Winrate {m['winrate']*100:.0f}%  "
                          f"PF {m['pf']:.2f}  Exp {m['exp_r']:+.2f}R  Sharpe {m['sharpe']:.2f}  MaxDD {m['max_dd']*100:.1f}%  "
                          f"Rendite {m['ret']*100:+.1f}%  | Buy&Hold {bh['ret']*100:+.1f}% (DD {bh['max_dd']*100:.0f}%)")
                    print(f"    Jahre: " + "  ".join(f"{y}:{v*100:+.1f}%" for y, v in sorted(fr['years'].items())))
                    print(f"    Monte-Carlo: DD Median {mc['dd_median']*100:.1f}%  95% {mc['dd_p95']*100:.1f}%  "
                          f"P(>=15% DD) {mc['p_kill']*100:.0f}%  P(>=50% DD) {mc['p_ruin']*100:.1f}%")
                    print(f"    Kill-Switch ausgeloest: {fr['killed']}  Tages-Limit-Ereignisse: {fr['events'].count('DAILY_LIMIT')}")
                    print(f"    -> {g}")
                    results.append({"market": market, "strategy": name, "interval": a.interval, "metrics": m, "mc": mc,
                                    "years": fr["years"], "bh": bh, "gate": g, "windows": [], "mode": "fixed"})
            continue
        for name in a.strategies.split(","):
            print(f"  Walk-Forward {market} / {name} ...", flush=True)
            wf = walk_forward(ts, X, fund, name, market, rcfg, costs, capital)
            bh = buy_hold(ts, X, wf["oos_start_idx"], wf["oos_end_idx"])
            wf["bh"] = bh
            wf["gate"] = gate(wf["metrics"], wf["mc"])
            results.append({"market": market, "strategy": name, **{k: v for k, v in wf.items()
                                                                    if k not in ("trades", "curve")}})
            m, mc = wf["metrics"], wf["mc"]
            print(f"    Trades {m['n']}  Winrate {m['winrate']*100:.0f}%  PF {m['pf']:.2f}  "
                  f"Exp {m['exp_r']:+.2f}R  Sharpe {m['sharpe']:.2f}  MaxDD {m['max_dd']*100:.1f}%  "
                  f"Rendite(OOS) {m['ret']*100:+.1f}%  | Buy&Hold {bh['ret']*100:+.1f}% (DD {bh['max_dd']*100:.0f}%)")
            if mc.get("valid") or mc.get("n_sims"):
                print(f"    Monte-Carlo: DD Median {mc['dd_median']*100:.1f}%  95% {mc['dd_p95']*100:.1f}%  "
                      f"P(>=15% DD) {mc['p_kill']*100:.0f}%  P(>=50% DD) {mc['p_ruin']*100:.1f}%")
            print(f"    -> {wf['gate']}")

    # Report
    with open(os.path.join(a.out, "results.json"), "w") as f:
        json.dump(results, f, indent=2, default=str)
    md = ["# Backtest-Report (Walk-Forward, nur Out-of-Sample)", "",
          f"Kapital {capital} USDT, Gebuehren Spot {costs.fee_spot*100:.3f}% / Perp {costs.fee_perp*100:.3f}%, "
          f"Slippage {costs.slippage*100:.3f}% pro Ausfuehrung. Keine Garantie fuer die Zukunft.", "",
          "| Markt | Strategie | Trades | Winrate | PF | Exp. R | Sharpe | MaxDD | Rendite OOS | Buy&Hold | MC-DD 95% | Gate |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        m, mc = r["metrics"], r["mc"]
        md.append(f"| {r['market']} | {r['strategy']} | {m['n']} | {m['winrate']*100:.0f}% | {m['pf']:.2f} | "
                  f"{m['exp_r']:+.2f} | {m['sharpe']:.2f} | {m['max_dd']*100:.1f}% | {m['ret']*100:+.1f}% | "
                  f"{r['bh']['ret']*100:+.1f}% | {('%.1f%%' % (mc['dd_p95']*100)) if mc.get('dd_p95') is not None else 'n/a'} | {r['gate']} |")
    with open(os.path.join(a.out, "backtest_report.md"), "w") as f:
        f.write("\n".join(md) + "\n")
    print("\nReport:", os.path.join(a.out, "backtest_report.md"))
    ok = [r for r in results if r["gate"].startswith("GO")]
    print("EMPFEHLUNG:", (f"{ok[0]['market']} / {ok[0]['strategy']}" if ok else
                          "keine Kombination besteht das Gate -> NICHT live gehen"))


if __name__ == "__main__":
    main()
