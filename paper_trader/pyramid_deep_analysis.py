"""Vertiefte Pyramiding-Analyse (Nachkaufen bei Gewinn).

Reine Analyse-Datei, NICHT Teil des Live-Bots. Liest config/data/strategy/
risk/metrics nur lesend. Veraendert nichts an config.py, portfolio.py,
dashboard.py, runner.py, dem Docker-Deploy oder data/portfolio_state.json.

Erweitert die erste Pyramiding-Untersuchung aus
analysis_hebel_pyramide_martingale.py um:
  1) breiteren Schwellen-Sweep (5/8/10/12/15/20/25%) x Tranchengroesse
     (voll vs. halb)
  2) Robustheits-Check ueber zwei Zeitfenster (~208 Tage / ~416 Tage)
  3) Pro-Asset-Aufschluesselung der besten Konfiguration
  4) Vergleich max. 1 vs. max. 2 Nachkauf-Tranchen

Aufruf: .venv/bin/python pyramid_deep_analysis.py
"""

from __future__ import annotations

import json
import os
import tempfile
import time

import config
import data
import strategy
import risk
from metrics import max_drawdown as mdd_from_curve

MIN_WINDOW = max(config.SLOW_MA, config.RSI_PERIOD) + 2
CACHE_DIR = tempfile.gettempdir()


def _cache_path(num_candles: int) -> str:
    return os.path.join(CACHE_DIR, f"pyramid_klines_cache_{num_candles}.json")


def load_klines(num_candles: int) -> dict:
    path = _cache_path(num_candles)
    if os.path.exists(path):
        with open(path) as f:
            cached = json.load(f)
        if set(cached.get("data", {}).keys()) == set(config.UNIVERSE):
            print(f"[{num_candles}] Nutze gecachte Kursdaten ({path})")
            return cached["data"]

    print(f"[{num_candles}] Hole Kerzen fuer {len(config.UNIVERSE)} Assets von Binance ...")
    out = {}
    for asset, symbol in config.BINANCE_SYMBOLS.items():
        t0 = time.time()
        if num_candles > 1000:
            candles = data.fetch_extended_klines(symbol, config.KLINE_INTERVAL, num_candles)
        else:
            candles = data.fetch_klines(symbol, config.KLINE_INTERVAL, num_candles)
        out[asset] = {
            "closes": [c["close"] for c in candles],
            "highs": [c["high"] for c in candles],
            "lows": [c["low"] for c in candles],
        }
        print(f"  {asset:16s} {len(candles):5d} Kerzen ({time.time()-t0:.1f}s)")

    with open(path, "w") as f:
        json.dump({"num_candles": num_candles, "data": out}, f)
    return out


def simulate_baseline(closes, highs, lows):
    cash = config.START_CAPITAL_USD
    position = None
    trades = []
    equity_curve = []

    for i in range(MIN_WINDOW, len(closes)):
        window = closes[: i + 1]
        price = closes[i]

        if position is not None:
            if lows[i] <= position["stop_loss"]:
                exit_price = position["stop_loss"]
                cash += position["quantity"] * exit_price
                trades.append({"pct": (exit_price / position["entry_price"] - 1) * 100, "reason": "STOP_LOSS"})
                position = None
            elif highs[i] >= position["take_profit"]:
                exit_price = position["take_profit"]
                cash += position["quantity"] * exit_price
                trades.append({"pct": (exit_price / position["entry_price"] - 1) * 100, "reason": "TAKE_PROFIT"})
                position = None

        signal = strategy.generate_signal(
            window, config.FAST_MA, config.SLOW_MA, config.RSI_PERIOD,
            config.RSI_OVERBOUGHT, config.RSI_OVERSOLD,
        )

        if position is None and signal == "BUY":
            spend = risk.position_size(cash, config.MAX_RISK_PER_TRADE)
            if spend > 0:
                cash -= spend
                position = {
                    "entry_price": price, "quantity": spend / price,
                    "stop_loss": price * (1 - config.STOP_LOSS_PCT),
                    "take_profit": price * (1 + config.TAKE_PROFIT_PCT),
                }
        elif position is not None and signal == "SELL":
            exit_price = price
            cash += position["quantity"] * exit_price
            trades.append({"pct": (exit_price / position["entry_price"] - 1) * 100, "reason": "SIGNAL"})
            position = None

        mark = cash + (position["quantity"] * price if position else 0)
        equity_curve.append({"equity": mark})

    final_equity = cash + (position["quantity"] * closes[-1] if position else 0)
    return {
        "final_equity": final_equity,
        "return_pct": (final_equity / config.START_CAPITAL_USD - 1) * 100,
        "num_trades": len(trades),
        "max_drawdown_pct": mdd_from_curve(equity_curve) * 100,
        "win_rate_pct": (sum(1 for t in trades if t["pct"] > 0) / len(trades) * 100) if trades else 0.0,
    }


def simulate_pyramid(closes, highs, lows, activation_pct: float,
                      tranche_fraction: float = 1.0, max_tranches: int = 1):
    """max_tranches = maximale Anzahl ZUSAETZLICHER Tranchen (1 = eine
    Aufstockung total, 2 = bis zu zwei Aufstockungen). tranche_fraction
    skaliert die Groesse jeder Zusatz-Tranche relativ zur normalen
    Positionsgroessen-Regel (1.0 = voll, 0.5 = halb)."""
    cash = config.START_CAPITAL_USD
    position = None  # entry_price(avg), quantity, stop_loss, take_profit, tranches_added
    trades = []
    equity_curve = []

    for i in range(MIN_WINDOW, len(closes)):
        window = closes[: i + 1]
        price = closes[i]

        if position is not None:
            if lows[i] <= position["stop_loss"]:
                exit_price = position["stop_loss"]
                cash += position["quantity"] * exit_price
                trades.append({"pct": (exit_price / position["entry_price"] - 1) * 100, "reason": "STOP_LOSS"})
                position = None
            elif highs[i] >= position["take_profit"]:
                exit_price = position["take_profit"]
                cash += position["quantity"] * exit_price
                trades.append({"pct": (exit_price / position["entry_price"] - 1) * 100, "reason": "TAKE_PROFIT"})
                position = None

        signal = strategy.generate_signal(
            window, config.FAST_MA, config.SLOW_MA, config.RSI_PERIOD,
            config.RSI_OVERBOUGHT, config.RSI_OVERSOLD,
        )

        if position is not None and position["tranches_added"] < max_tranches:
            unrealized_pct = price / position["entry_price"] - 1
            current_rsi = strategy.rsi(window, config.RSI_PERIOD)
            if unrealized_pct >= activation_pct * (position["tranches_added"] + 1) and current_rsi < config.RSI_OVERBOUGHT:
                add_spend = risk.position_size(cash, config.MAX_RISK_PER_TRADE) * tranche_fraction
                if add_spend > 0:
                    cash -= add_spend
                    add_qty = add_spend / price
                    total_qty = position["quantity"] + add_qty
                    new_avg_entry = (position["quantity"] * position["entry_price"] + add_qty * price) / total_qty
                    position["quantity"] = total_qty
                    position["entry_price"] = new_avg_entry
                    position["stop_loss"] = new_avg_entry * (1 - config.STOP_LOSS_PCT)
                    position["take_profit"] = new_avg_entry * (1 + config.TAKE_PROFIT_PCT)
                    position["tranches_added"] += 1

        if position is None and signal == "BUY":
            spend = risk.position_size(cash, config.MAX_RISK_PER_TRADE)
            if spend > 0:
                cash -= spend
                position = {
                    "entry_price": price, "quantity": spend / price,
                    "stop_loss": price * (1 - config.STOP_LOSS_PCT),
                    "take_profit": price * (1 + config.TAKE_PROFIT_PCT),
                    "tranches_added": 0,
                }
        elif position is not None and signal == "SELL":
            exit_price = price
            cash += position["quantity"] * exit_price
            trades.append({"pct": (exit_price / position["entry_price"] - 1) * 100, "reason": "SIGNAL"})
            position = None

        mark = cash + (position["quantity"] * price if position else 0)
        equity_curve.append({"equity": mark})

    final_equity = cash + (position["quantity"] * closes[-1] if position else 0)
    return {
        "final_equity": final_equity,
        "return_pct": (final_equity / config.START_CAPITAL_USD - 1) * 100,
        "num_trades": len(trades),
        "max_drawdown_pct": mdd_from_curve(equity_curve) * 100,
        "win_rate_pct": (sum(1 for t in trades if t["pct"] > 0) / len(trades) * 100) if trades else 0.0,
    }


def run_universe(klines: dict, sim_fn, **kwargs) -> dict:
    return {asset: sim_fn(d["closes"], d["highs"], d["lows"], **kwargs) for asset, d in klines.items()}


def summarize(results: dict, baseline: dict) -> dict:
    n = len(results)
    total_return = sum(r["return_pct"] for r in results.values())
    total_dd = sum(r["max_drawdown_pct"] for r in results.values())
    improved = sum(1 for a in results if results[a]["return_pct"] > baseline[a]["return_pct"])
    worsened = sum(1 for a in results if results[a]["return_pct"] < baseline[a]["return_pct"])
    unchanged = n - improved - worsened
    return {
        "sum_return_pct": total_return,
        "avg_return_pct": total_return / n,
        "avg_dd_pct": total_dd / n,
        "improved": improved,
        "worsened": worsened,
        "unchanged": unchanged,
    }


def main():
    print("=" * 70)
    print("VERTIEFTE PYRAMIDING-ANALYSE")
    print("=" * 70)

    # ---- Fenster 1: ~208 Tage (10000 Kerzen), Basis fuer breiten Sweep ----
    klines_208 = load_klines(10000)
    baseline_208 = run_universe(klines_208, simulate_baseline)
    base_sum_208 = sum(r["return_pct"] for r in baseline_208.values())
    base_dd_208 = sum(r["max_drawdown_pct"] for r in baseline_208.values()) / len(baseline_208)
    print(f"\nBaseline (208 Tage, kein Pyramiding): Summe={base_sum_208:.1f}%  ØDD={base_dd_208:.1f}%")

    print("\n--- Breiter Schwellen-Sweep (volle Tranche, max. 1 Zusatz-Tranche), 208 Tage ---")
    thresholds = [0.05, 0.08, 0.10, 0.12, 0.15, 0.20, 0.25]
    sweep_full = {}
    for act in thresholds:
        res = run_universe(klines_208, simulate_pyramid, activation_pct=act, tranche_fraction=1.0, max_tranches=1)
        s = summarize(res, baseline_208)
        sweep_full[act] = (res, s)
        print(f"  Aktivierung=+{act*100:4.0f}%  Summe={s['sum_return_pct']:7.1f}%  ØDD={s['avg_dd_pct']:5.1f}%  "
              f"besser={s['improved']:2d}  schlechter={s['worsened']:2d}")

    print("\n--- Gleicher Sweep, aber halbe Tranchengroesse, 208 Tage ---")
    sweep_half = {}
    for act in thresholds:
        res = run_universe(klines_208, simulate_pyramid, activation_pct=act, tranche_fraction=0.5, max_tranches=1)
        s = summarize(res, baseline_208)
        sweep_half[act] = (res, s)
        print(f"  Aktivierung=+{act*100:4.0f}%  Summe={s['sum_return_pct']:7.1f}%  ØDD={s['avg_dd_pct']:5.1f}%  "
              f"besser={s['improved']:2d}  schlechter={s['worsened']:2d}")

    # Beste 1-2 Konfigurationen (volle Tranche) nach Summe waehlen, fuer Cross-Window-Check
    best_full = sorted(sweep_full.items(), key=lambda kv: kv[1][1]["sum_return_pct"], reverse=True)[:2]
    best_half = sorted(sweep_half.items(), key=lambda kv: kv[1][1]["sum_return_pct"], reverse=True)[:1]
    print(f"\nBeste volle-Tranche-Kandidaten (208T): {[f'+{a*100:.0f}%' for a,_ in best_full]}")
    print(f"Bester halbe-Tranche-Kandidat (208T): {[f'+{a*100:.0f}%' for a,_ in best_half]}")

    # ---- Fenster 2: ~416 Tage (20000 Kerzen), Robustheits-Check ----
    print("\n" + "=" * 70)
    klines_416 = load_klines(20000)
    baseline_416 = run_universe(klines_416, simulate_baseline)
    base_sum_416 = sum(r["return_pct"] for r in baseline_416.values())
    base_dd_416 = sum(r["max_drawdown_pct"] for r in baseline_416.values()) / len(baseline_416)
    print(f"Baseline (416 Tage, kein Pyramiding): Summe={base_sum_416:.1f}%  ØDD={base_dd_416:.1f}%")

    cross_window = {}
    candidates = [(a, "voll", 1.0) for a, _ in best_full] + [(a, "halb", 0.5) for a, _ in best_half]
    print("\n--- Cross-Window-Check der besten Kandidaten auf 416 Tagen ---")
    for act, label, frac in candidates:
        res = run_universe(klines_416, simulate_pyramid, activation_pct=act, tranche_fraction=frac, max_tranches=1)
        s = summarize(res, baseline_416)
        cross_window[(act, label)] = (res, s)
        print(f"  Aktivierung=+{act*100:.0f}% ({label})  Summe={s['sum_return_pct']:7.1f}%  ØDD={s['avg_dd_pct']:5.1f}%  "
              f"besser={s['improved']:2d}  schlechter={s['worsened']:2d}  "
              f"(208T war: Summe={ (sweep_full if label=='voll' else sweep_half)[act][1]['sum_return_pct']:.1f}%)")

    # ---- Max 1 vs max 2 Tranchen, fuer den besten robusten Kandidaten ----
    # (gewaehlt nach Durchsicht der obigen Ergebnisse unten im Text)
    print("\n--- Vergleich max. 1 vs. max. 2 Zusatz-Tranchen (bester 208T-Kandidat, volle Tranche) ---")
    best_act = best_full[0][0]
    for max_tr in (1, 2):
        res208 = run_universe(klines_208, simulate_pyramid, activation_pct=best_act, tranche_fraction=1.0, max_tranches=max_tr)
        s208 = summarize(res208, baseline_208)
        res416 = run_universe(klines_416, simulate_pyramid, activation_pct=best_act, tranche_fraction=1.0, max_tranches=max_tr)
        s416 = summarize(res416, baseline_416)
        print(f"  max_tranchen={max_tr}  208T: Summe={s208['sum_return_pct']:7.1f}% ØDD={s208['avg_dd_pct']:5.1f}%   "
              f"416T: Summe={s416['sum_return_pct']:7.1f}% ØDD={s416['avg_dd_pct']:5.1f}%")

    # ---- Pro-Asset-Aufschluesselung des finalen Kandidaten (208T) ----
    print(f"\n--- Pro-Asset-Detail: Aktivierung=+{best_act*100:.0f}%, volle Tranche, max 1, 208 Tage ---")
    final_res = sweep_full[best_act][0]
    rows = []
    for asset in config.UNIVERSE:
        b = baseline_208[asset]["return_pct"]
        p = final_res[asset]["return_pct"]
        diff = p - b
        rows.append((asset, b, p, diff, final_res[asset]["max_drawdown_pct"]))
        print(f"  {asset:14s} baseline={b:7.1f}%  pyramid={p:7.1f}%  diff={diff:+6.1f}pp  ddPyramid={final_res[asset]['max_drawdown_pct']:5.1f}%")

    # Alles fuer den Report-Writer sichern
    out = {
        "base_sum_208": base_sum_208, "base_dd_208": base_dd_208,
        "base_sum_416": base_sum_416, "base_dd_416": base_dd_416,
        "sweep_full": {str(a): s for a, (_, s) in sweep_full.items()},
        "sweep_half": {str(a): s for a, (_, s) in sweep_half.items()},
        "cross_window": {f"{a}_{l}": s for (a, l), (_, s) in cross_window.items()},
        "best_act": best_act,
        "per_asset": rows,
    }
    with open(os.path.join(tempfile.gettempdir(), "pyramid_deep_results.json"), "w") as f:
        json.dump(out, f, indent=2, default=str)

    print("\nFertig. Rohdaten in", os.path.join(tempfile.gettempdir(), "pyramid_deep_results.json"))


if __name__ == "__main__":
    main()
