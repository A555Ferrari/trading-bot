"""Spielt eine Strategie-Konfig (variants/*.yaml) mit vergangenen Boersendaten auf dem Rechner durch.

Gleiche Engine, gleiche Gebuehren/Slippage, gleiche Risiko-Regeln (inkl. Kill-Switch) wie der Bot.
Daten: Bybit-Spot-Kerzen (oeffentlich, wird in data/cache zwischengespeichert).

  python -m bot.replay --config variants/e.yaml                       # ganze verfuegbare Historie
  python -m bot.replay --config variants/a.yaml --from 2022-01-01 --to 2022-12-31   # z. B. das Baerenjahr 2022
  python -m bot.replay --config variants/e.yaml --capital-chf 1000

Das ist ein Backtest mit der Bot-Logik, keine Garantie fuer die Zukunft.
"""
from __future__ import annotations

import argparse
import csv
import os
import time

from . import backtest as B
from . import data as D
from . import strategy as S
from .montecarlo import monte_carlo
from .risk import RiskConfig


def _ym(ts_ms: int) -> str:
    return time.strftime("%Y-%m", time.gmtime(ts_ms / 1000))


def monthly(curve: list, start_equity: float) -> list:
    """[(YYYY-MM, Gewinn in USDT, Rendite)] aus der Equity-Kurve (letzter Stand je Monat)."""
    last: dict = {}
    for ts, e in curve:
        last[_ym(ts)] = e
    out, prev = [], start_equity
    for m in sorted(last):
        out.append((m, last[m] - prev, (last[m] / prev - 1) if prev else 0.0))
        prev = last[m]
    return out


def _parse_date(s: str | None, default: int) -> int:
    if not s:
        return default
    return int(time.mktime(time.strptime(s, "%Y-%m-%d")) * 1000) - time.timezone * 1000


def run(cfg: dict, years: float, date_from: str | None, date_to: str | None, capital_usdt: float,
        cache: str = "data/cache") -> dict:
    market = cfg.get("market", "spot")
    iv = str(cfg.get("interval", "240"))
    symbols = cfg["symbols"]
    category = "spot" if market == "spot" else "linear"
    candles = {s: D.fetch_klines(s, category, iv, years, cache, refresh=True) for s in symbols}
    ts, X, fund = B.prepare(candles, None, D.INTERVAL_MS[iv])
    rc, cs = cfg.get("risk", {}), cfg.get("costs", {})
    rcfg = RiskConfig(risk_per_trade_pct=rc.get("risk_per_trade_pct", 1.0),
                      max_open_positions=rc.get("max_open_positions", 2),
                      allow_correlated_double=rc.get("allow_correlated_double", False),
                      daily_loss_limit_pct=rc.get("daily_loss_limit_pct", 3.0),
                      max_drawdown_pct=rc.get("max_drawdown_pct", 15.0),
                      max_leverage=1.0 if market == "spot" else min(2.0, rc.get("max_leverage_perp", 2.0)))
    costs = B.Costs(cs.get("taker_fee_spot", 0.001), cs.get("taker_fee_perp", 0.00055), cs.get("slippage", 0.0002))
    name = cfg["strategy"]
    p = S.DEFAULTS[name].with_(**((cfg.get("params") or {}).get(name) or {}))
    t_from = _parse_date(date_from, ts[0])
    t_to = _parse_date(date_to, ts[-1]) + 86_400_000 if date_to else ts[-1] + 1
    start = max(B.WARMUP, next((i for i, t in enumerate(ts) if t >= t_from), len(ts)))
    end = next((i for i, t in enumerate(ts) if t >= t_to), len(ts))
    if end - start < 10:
        raise SystemExit("Zeitraum zu kurz oder ausserhalb der verfuegbaren Daten "
                         f"({_ym(ts[0])} bis {_ym(ts[-1])}, erste {B.WARMUP} Kerzen dienen als Anlauf).")
    r = B.simulate(ts, X, fund, p, market, start, end, capital_usdt, rcfg, costs)
    bpd = 1440 // int(iv)
    m = B.metrics(r["trades"], r["curve"], capital_usdt, bpd)
    mc = monte_carlo([t["ret"] for t in r["trades"]], kill_dd=rcfg.max_drawdown_pct / 100.0, ruin_dd=0.5)
    return {"ts": ts, "start": start, "end": end, "r": r, "m": m, "mc": mc, "symbols": symbols,
            "bh": B.buy_hold(ts, X, start, end), "bpy": bpd * 365.25}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="variants/e.yaml")
    ap.add_argument("--years", type=float, default=6.0, help="wie weit zurueck Daten laden")
    ap.add_argument("--from", dest="date_from", default=None, help="Start, z. B. 2022-01-01")
    ap.add_argument("--to", dest="date_to", default=None, help="Ende, z. B. 2022-12-31")
    ap.add_argument("--capital-chf", type=float, default=250.0)
    ap.add_argument("--chf-per-usdt", type=float, default=None, help="Standard: aus config (250 CHF = capital_usdt)")
    ap.add_argument("--cache", default="data/cache")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args()

    cfg = B.load_cfg(a.config)
    cap_usdt = float(cfg.get("capital_usdt", 280.0))
    fx = a.chf_per_usdt or (a.capital_chf / cap_usdt)
    if a.capital_chf != 250.0 and not a.chf_per_usdt:
        fx = 250.0 / cap_usdt
        cap_usdt = a.capital_chf / fx
    res = run(cfg, a.years, a.date_from, a.date_to, cap_usdt, a.cache)
    ts, s0, e0, r, m, mc = res["ts"], res["start"], res["end"], res["r"], res["m"], res["mc"]
    yrs = (e0 - s0) / res["bpy"]
    end_eq = r["final_equity"]
    cagr = (end_eq / cap_usdt) ** (1 / yrs) - 1 if end_eq > 0 and yrs > 0 else -1.0
    mon = monthly(r["curve"], cap_usdt)
    best, worst = max(mon, key=lambda x: x[1]), min(mon, key=lambda x: x[1])
    neg = sum(1 for x in mon if x[1] < 0)
    print(f"\n== {os.path.basename(a.config)}: {cfg['strategy']}, Coins {', '.join(x.replace('USDT','') for x in res['symbols'])} ==")
    print(f"Zeitraum {_ym(ts[s0])} bis {_ym(ts[e0-1])} ({yrs:.1f} Jahre), Start {cap_usdt*fx:.0f} CHF, "
          f"Gebuehr {cfg.get('costs',{}).get('taker_fee_spot',0.001)*100:.2f} %, Slippage {cfg.get('costs',{}).get('slippage',0.0002)*100:.2f} %")
    print(f"Ende: {end_eq*fx:.0f} CHF  ({(end_eq/cap_usdt-1)*100:+.0f} % gesamt, {cagr*100:+.1f} % pro Jahr)")
    print(f"Durchschnitt pro Monat: {(end_eq-cap_usdt)*fx/max(1,len(mon)):+.1f} CHF (nach Gebuehren, vor Strom/Hardware)")
    print(f"Bester Monat {best[0]}: {best[1]*fx:+.1f} CHF | schlechtester {worst[0]}: {worst[1]*fx:+.1f} CHF | Verlustmonate {neg} von {len(mon)}")
    print(f"Max. Drawdown {m['max_dd']*100:.1f} % | Trades {m['n']} | Trefferquote {m['winrate']*100:.0f} % | Profitfaktor {m['pf']:.2f} | Kill-Switch ausgeloest: {r['killed']}")
    print(f"Zum Vergleich Buy&Hold dieser Coins: {m_bh(res)}")
    if mc.get("n_sims"):
        print(f"Monte-Carlo (Reihenfolge der Trades gemischt): Drawdown Median {mc['dd_median']*100:.0f} %, 95 % {mc['dd_p95']*100:.0f} %")
    years: dict = {}
    for ym, pnl, _ in mon:
        years[ym[:4]] = years.get(ym[:4], 0.0) + pnl
    print("Pro Jahr (CHF): " + "  ".join(f"{y}: {v*fx:+.0f}" for y, v in sorted(years.items())))
    os.makedirs(a.out, exist_ok=True)
    out = os.path.join(a.out, f"replay_{os.path.splitext(os.path.basename(a.config))[0]}.csv")
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Einstieg", "Ausstieg", "Symbol", "Seite", "Einstiegspreis", "Ausstiegspreis", "PnL_USDT", "PnL_CHF", "R", "Grund"])
        for t in r["trades"]:
            w.writerow([time.strftime("%Y-%m-%d %H:%M", time.gmtime(t["entry_ts"] / 1000)),
                        time.strftime("%Y-%m-%d %H:%M", time.gmtime(t["exit_ts"] / 1000)), t["sym"], t["side"],
                        f"{t['entry']:.4f}", f"{t['exit']:.4f}", f"{t['pnl']:.3f}", f"{t['pnl']*fx:.3f}", f"{t['r']:.2f}", t["reason"]])
    print(f"Alle Trades: {out}")
    print("Hinweis: Backtest, keine Garantie. Die Zeitspanne enthaelt Boom- und Baerenjahre; Vergangenheit wiederholt sich nicht 1:1.")


def m_bh(res: dict) -> str:
    bh = res["bh"]
    return f"{bh['ret']*100:+.0f} % (Drawdown {bh['max_dd']*100:.0f} %)"


if __name__ == "__main__":
    main()
