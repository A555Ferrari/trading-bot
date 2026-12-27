"""Analyse: Hebel, Pyramiding, Martingale/Verdopplung.

Reine Analyse-Datei, NICHT Teil des Live-Bots. Importiert bestehende
Module nur lesend (config, data, strategy, risk, metrics) - veraendert
nichts an config.py, portfolio.py, dem Docker-Deploy oder
data/portfolio_state.json.

Baut eigene, eigenstaendige Simulationen (kein Import der Portfolio-Klasse),
weil Hebel/Pyramiding/Martingale grundlegend andere Positions- und
P&L-Mechanik brauchen als das bestehende Spot-Only-Portfolio.

Aufruf: .venv/bin/python analysis_hebel_pyramide_martingale.py
"""

from __future__ import annotations

import json
import os
import random
import statistics
import tempfile
import time

import config
import data
import strategy
import risk
from metrics import max_drawdown as mdd_from_curve

NUM_CANDLES = 10000  # ~208 Tage bei 30min-Kerzen, gleiche Basis wie bisherige Analysen
CACHE_FILE = os.path.join(tempfile.gettempdir(), "analysis_klines_cache.json")


# ---------------------------------------------------------------------------
# Daten holen + cachen (einmal pro Asset, fuer alle drei Analysen wiederverwendet)
# ---------------------------------------------------------------------------

def load_all_klines() -> dict:
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE) as f:
            cached = json.load(f)
        if cached.get("num_candles") == NUM_CANDLES and set(cached.get("data", {}).keys()) == set(config.UNIVERSE):
            print(f"Nutze gecachte Kursdaten ({CACHE_FILE})")
            return cached["data"]

    print(f"Hole {NUM_CANDLES} Kerzen fuer {len(config.UNIVERSE)} Assets von Binance ...")
    out = {}
    for asset, symbol in config.BINANCE_SYMBOLS.items():
        t0 = time.time()
        candles = data.fetch_extended_klines(symbol, config.KLINE_INTERVAL, NUM_CANDLES)
        out[asset] = {
            "closes": [c["close"] for c in candles],
            "highs": [c["high"] for c in candles],
            "lows": [c["low"] for c in candles],
        }
        print(f"  {asset:16s} {len(candles):5d} Kerzen ({time.time()-t0:.1f}s)")

    with open(CACHE_FILE, "w") as f:
        json.dump({"num_candles": NUM_CANDLES, "data": out}, f)
    return out


MIN_WINDOW = max(config.SLOW_MA, config.RSI_PERIOD) + 2


# ---------------------------------------------------------------------------
# 1) BASELINE - fixed-fractional, kein Hebel, kein Pyramiding (Referenz)
#    Liefert auch die rohen Trade-Returns fuer die Monte-Carlo-Simulation.
# ---------------------------------------------------------------------------

def simulate_baseline(closes, highs, lows):
    cash = config.START_CAPITAL_USD
    position = None  # dict: entry_price, quantity, stop_loss, take_profit
    trades = []       # dict: entry_price, exit_price, pct_return, reason
    equity_curve = []

    for i in range(MIN_WINDOW, len(closes)):
        window = closes[: i + 1]
        price = closes[i]

        if position is not None:
            if lows[i] <= position["stop_loss"]:
                exit_price = position["stop_loss"]
                cash += position["quantity"] * exit_price
                trades.append({"entry": position["entry_price"], "exit": exit_price,
                                "pct": (exit_price / position["entry_price"] - 1) * 100,
                                "reason": "STOP_LOSS"})
                position = None
            elif highs[i] >= position["take_profit"]:
                exit_price = position["take_profit"]
                cash += position["quantity"] * exit_price
                trades.append({"entry": position["entry_price"], "exit": exit_price,
                                "pct": (exit_price / position["entry_price"] - 1) * 100,
                                "reason": "TAKE_PROFIT"})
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
                    "entry_price": price,
                    "quantity": spend / price,
                    "stop_loss": price * (1 - config.STOP_LOSS_PCT),
                    "take_profit": price * (1 + config.TAKE_PROFIT_PCT),
                }
        elif position is not None and signal == "SELL":
            exit_price = price
            cash += position["quantity"] * exit_price
            trades.append({"entry": position["entry_price"], "exit": exit_price,
                            "pct": (exit_price / position["entry_price"] - 1) * 100,
                            "reason": "SIGNAL"})
            position = None

        mark = cash + (position["quantity"] * price if position else 0)
        equity_curve.append({"equity": mark})

    final_equity = cash + (position["quantity"] * closes[-1] if position else 0)
    return {
        "final_equity": final_equity,
        "return_pct": (final_equity / config.START_CAPITAL_USD - 1) * 100,
        "trades": trades,
        "num_trades": len(trades),
        "max_drawdown_pct": mdd_from_curve(equity_curve) * 100,
        "win_rate_pct": (sum(1 for t in trades if t["pct"] > 0) / len(trades) * 100) if trades else 0.0,
    }


# ---------------------------------------------------------------------------
# 2) HEBEL (Leverage) - gleiche Signale, aber Margin-Position mit Hebel.
#    Liquidation vereinfacht als entry * (1 - 1/leverage) fuer Long
#    (Standardformel ohne Maintenance-Margin-Puffer, ohne Funding-Kosten,
#    ohne Spread - das ist die GUENSTIGSTE realistische Annahme fuer den
#    Trader; echte Boersen liquidieren i.d.R. etwas frueher und ziehen
#    zusaetzlich Funding-Gebuehren ab. Modell ist also Best-Case.)
# ---------------------------------------------------------------------------

def simulate_leverage(closes, highs, lows, leverage: float):
    cash = config.START_CAPITAL_USD
    position = None
    trades = []
    equity_curve = []
    liquidation_events = 0
    halted = False
    halt_index = None

    for i in range(MIN_WINDOW, len(closes)):
        window = closes[: i + 1]
        price = closes[i]

        if position is not None:
            liq_price = position["entry_price"] * (1 - 1.0 / leverage)
            stop_price = position["stop_loss"]
            # Der hoehere (naeher am Einstieg liegende) der beiden Preise
            # wird zuerst erreicht, wenn der Kurs faellt.
            trigger_price = max(stop_price, liq_price)
            is_liquidation = liq_price >= stop_price  # nur relevant bei sehr hohem Hebel

            exited = False
            if lows[i] <= trigger_price:
                exit_price = trigger_price
                price_change_pct = exit_price / position["entry_price"] - 1
                margin_pnl_pct = max(-1.0, price_change_pct * leverage)  # nie unter -100% (Best Case: keine Nachschusspflicht)
                margin_after = position["margin"] * (1 + margin_pnl_pct)
                cash += margin_after
                reason = "LIQUIDATION" if is_liquidation else "STOP_LOSS"
                if is_liquidation:
                    liquidation_events += 1
                trades.append({"entry": position["entry_price"], "exit": exit_price,
                                "margin_pnl_pct": margin_pnl_pct * 100, "reason": reason})
                position = None
                exited = True
            elif highs[i] >= position["take_profit"]:
                exit_price = position["take_profit"]
                price_change_pct = exit_price / position["entry_price"] - 1
                margin_pnl_pct = price_change_pct * leverage
                margin_after = position["margin"] * (1 + margin_pnl_pct)
                cash += margin_after
                trades.append({"entry": position["entry_price"], "exit": exit_price,
                                "margin_pnl_pct": margin_pnl_pct * 100, "reason": "TAKE_PROFIT"})
                position = None
                exited = True

        signal = strategy.generate_signal(
            window, config.FAST_MA, config.SLOW_MA, config.RSI_PERIOD,
            config.RSI_OVERBOUGHT, config.RSI_OVERSOLD,
        )

        if position is not None and not (lows[i] <= max(position["stop_loss"], position["entry_price"] * (1 - 1.0/leverage))) and signal == "SELL":
            exit_price = price
            price_change_pct = exit_price / position["entry_price"] - 1
            margin_pnl_pct = max(-1.0, price_change_pct * leverage)
            margin_after = position["margin"] * (1 + margin_pnl_pct)
            cash += margin_after
            trades.append({"entry": position["entry_price"], "exit": exit_price,
                            "margin_pnl_pct": margin_pnl_pct * 100, "reason": "SIGNAL"})
            position = None

        current_equity = cash + 0
        if position:
            price_change_pct = price / position["entry_price"] - 1
            margin_pnl_pct = max(-1.0, price_change_pct * leverage)
            current_equity = cash + position["margin"] * (1 + margin_pnl_pct)

        if not halted and current_equity < config.START_CAPITAL_USD * config.EMERGENCY_STOP_EQUITY_FRACTION:
            halted = True
            halt_index = i

        if position is None and signal == "BUY" and not halted:
            margin = risk.position_size(cash, config.MAX_RISK_PER_TRADE)
            if margin > 0:
                cash -= margin
                position = {
                    "entry_price": price,
                    "margin": margin,
                    "stop_loss": price * (1 - config.STOP_LOSS_PCT),
                    "take_profit": price * (1 + config.TAKE_PROFIT_PCT),
                }

        equity_curve.append({"equity": current_equity})

    final_equity = cash + 0
    if position:
        price_change_pct = closes[-1] / position["entry_price"] - 1
        margin_pnl_pct = max(-1.0, price_change_pct * leverage)
        final_equity = cash + position["margin"] * (1 + margin_pnl_pct)

    return {
        "leverage": leverage,
        "final_equity": final_equity,
        "return_pct": (final_equity / config.START_CAPITAL_USD - 1) * 100,
        "num_trades": len(trades),
        "max_drawdown_pct": mdd_from_curve(equity_curve) * 100,
        "liquidation_events": liquidation_events,
        "emergency_halt": halted,
        "halt_at_candle": halt_index,
    }


# ---------------------------------------------------------------------------
# 3) PYRAMIDING - Nachkaufen bei Gewinn (NICHT bei Verlust), max. 1 Zusatz-
#    Tranche pro Position, nur wenn Signal weiter bullisch (RSI < Ueberkauft-
#    Schwelle). Gewichteter Durchschnitts-Einstieg, SL/TP neu vom Schnitt.
# ---------------------------------------------------------------------------

def simulate_pyramid(closes, highs, lows, activation_pct: float):
    cash = config.START_CAPITAL_USD
    position = None  # entry_price(avg), quantity, stop_loss, take_profit, pyramided(bool)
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

        # Pyramiding-Zukauf: Position im Plus, Signal noch bullisch, noch nicht aufgestockt
        if position is not None and not position["pyramided"]:
            unrealized_pct = price / position["entry_price"] - 1
            current_rsi = strategy.rsi(window, config.RSI_PERIOD)
            if unrealized_pct >= activation_pct and current_rsi < config.RSI_OVERBOUGHT:
                add_spend = risk.position_size(cash, config.MAX_RISK_PER_TRADE)
                if add_spend > 0:
                    cash -= add_spend
                    add_qty = add_spend / price
                    total_qty = position["quantity"] + add_qty
                    new_avg_entry = (position["quantity"] * position["entry_price"] + add_qty * price) / total_qty
                    position["quantity"] = total_qty
                    position["entry_price"] = new_avg_entry
                    position["stop_loss"] = new_avg_entry * (1 - config.STOP_LOSS_PCT)
                    position["take_profit"] = new_avg_entry * (1 + config.TAKE_PROFIT_PCT)
                    position["pyramided"] = True

        if position is None and signal == "BUY":
            spend = risk.position_size(cash, config.MAX_RISK_PER_TRADE)
            if spend > 0:
                cash -= spend
                position = {
                    "entry_price": price,
                    "quantity": spend / price,
                    "stop_loss": price * (1 - config.STOP_LOSS_PCT),
                    "take_profit": price * (1 + config.TAKE_PROFIT_PCT),
                    "pyramided": False,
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
        "activation_pct": activation_pct * 100,
        "final_equity": final_equity,
        "return_pct": (final_equity / config.START_CAPITAL_USD - 1) * 100,
        "num_trades": len(trades),
        "max_drawdown_pct": mdd_from_curve(equity_curve) * 100,
        "win_rate_pct": (sum(1 for t in trades if t["pct"] > 0) / len(trades) * 100) if trades else 0.0,
    }


# ---------------------------------------------------------------------------
# 4) MARTINGALE (historisch, pro Asset) - fixe Basis-Einheit statt Prozent-
#    vom-aktuellen-Cash, verdoppelt sich nach jedem Verlust, Reset nach Gewinn.
#    Gedeckelt auf verfuegbares Cash (kann nicht mehr ausgeben als da ist -
#    das ist GENAU der Punkt, an dem ein echter Martingale-Spieler weiter-
#    hebeln/Schulden machen muesste, um "im System" zu bleiben).
# ---------------------------------------------------------------------------

def simulate_martingale_historical(closes, highs, lows):
    cash = config.START_CAPITAL_USD
    base_unit = config.START_CAPITAL_USD * config.MAX_RISK_PER_TRADE  # FIX, nicht neu berechnet
    consecutive_losses = 0
    position = None
    trades = []
    equity_curve = []
    hit_wall = False  # True sobald die Zieleinsatz-Groesse das verfuegbare Cash uebersteigt

    for i in range(MIN_WINDOW, len(closes)):
        window = closes[: i + 1]
        price = closes[i]

        if position is not None:
            if lows[i] <= position["stop_loss"]:
                exit_price = position["stop_loss"]
                cash += position["quantity"] * exit_price
                trades.append({"pct": (exit_price / position["entry_price"] - 1) * 100, "reason": "STOP_LOSS", "win": False})
                consecutive_losses += 1
                position = None
            elif highs[i] >= position["take_profit"]:
                exit_price = position["take_profit"]
                cash += position["quantity"] * exit_price
                trades.append({"pct": (exit_price / position["entry_price"] - 1) * 100, "reason": "TAKE_PROFIT", "win": True})
                consecutive_losses = 0
                position = None

        signal = strategy.generate_signal(
            window, config.FAST_MA, config.SLOW_MA, config.RSI_PERIOD,
            config.RSI_OVERBOUGHT, config.RSI_OVERSOLD,
        )

        if position is not None and signal == "SELL":
            exit_price = price
            cash += position["quantity"] * exit_price
            win = exit_price > position["entry_price"]
            trades.append({"pct": (exit_price / position["entry_price"] - 1) * 100, "reason": "SIGNAL", "win": win})
            consecutive_losses = 0 if win else consecutive_losses + 1
            position = None

        if position is None and signal == "BUY" and cash > 0.01:
            target_spend = base_unit * (2 ** consecutive_losses)
            spend = min(target_spend, cash)
            if target_spend > cash:
                hit_wall = True
            if spend > 0:
                cash -= spend
                position = {
                    "entry_price": price,
                    "quantity": spend / price,
                    "stop_loss": price * (1 - config.STOP_LOSS_PCT),
                    "take_profit": price * (1 + config.TAKE_PROFIT_PCT),
                }

        mark = cash + (position["quantity"] * price if position else 0)
        equity_curve.append({"equity": mark})

    final_equity = cash + (position["quantity"] * closes[-1] if position else 0)
    return {
        "final_equity": final_equity,
        "return_pct": (final_equity / config.START_CAPITAL_USD - 1) * 100,
        "num_trades": len(trades),
        "max_drawdown_pct": mdd_from_curve(equity_curve) * 100,
        "hit_wall": hit_wall,
        "trades": trades,
    }


# ---------------------------------------------------------------------------
# 5) MONTE CARLO: Ruin-Wahrscheinlichkeit Martingale vs. Fixed-Fractional
#    Zieht zufaellig (mit Zuruecklegen) aus der GEMESSENEN Trade-Return-
#    Verteilung der Baseline (gepoolt ueber alle 16 Assets) - kein
#    angenommenes Modell, sondern Bootstrap aus echten Backtest-Ergebnissen.
# ---------------------------------------------------------------------------

def monte_carlo_ruin(pooled_returns_pct: list, num_trades: int, num_paths: int,
                      base_risk_fraction: float, ruin_fraction: float, martingale: bool):
    """Gibt (ruin_prob, mean_final_return_pct, median_final_return_pct) zurueck.

    pooled_returns_pct: Liste von % Kursbewegungen pro abgeschlossenem Trade
    (z.B. [-10.0, +25.0, -3.2, ...]) - wird als Ziehung mit Zuruecklegen
    verwendet, um zufaellige Trade-Sequenzen zu simulieren.
    """
    ruin_count = 0
    finals = []
    base_unit = config.START_CAPITAL_USD * base_risk_fraction
    ruin_equity = config.START_CAPITAL_USD * ruin_fraction

    for _ in range(num_paths):
        cash = config.START_CAPITAL_USD
        consecutive_losses = 0
        ruined = False
        for _t in range(num_trades):
            if cash <= 0.001:
                ruined = True
                break
            pct = random.choice(pooled_returns_pct) / 100.0

            if martingale:
                target = base_unit * (2 ** consecutive_losses)
            else:
                target = cash * base_risk_fraction
            spend = min(target, cash)

            pnl = spend * pct
            cash = cash - spend + spend * (1 + pct)  # spend zurueck + P&L (aequivalent zu cash + pnl, explizit fuer Klarheit)

            if martingale:
                consecutive_losses = 0 if pct > 0 else consecutive_losses + 1

            if cash <= ruin_equity:
                ruined = True
                # nicht sofort abbrechen bei fixed-fractional (kann sich erholen,
                # bleibt aber "ruiniert" markiert wenn Schwelle je unterschritten wurde)

        ruin_count += 1 if ruined else 0
        finals.append((cash / config.START_CAPITAL_USD - 1) * 100)

    return {
        "ruin_prob_pct": ruin_count / num_paths * 100,
        "mean_final_return_pct": statistics.mean(finals),
        "median_final_return_pct": statistics.median(finals),
        "p5_final_return_pct": sorted(finals)[int(0.05 * num_paths)],
        "p95_final_return_pct": sorted(finals)[int(0.95 * num_paths)],
    }


def main():
    random.seed(42)  # Reproduzierbarkeit
    klines = load_all_klines()

    print("\n" + "=" * 70)
    print("1) BASELINE (Referenz, wie aktueller Live-Bot: fixed-fractional, kein Hebel)")
    print("=" * 70)
    baseline_results = {}
    all_pooled_returns = []
    for asset in config.UNIVERSE:
        d = klines[asset]
        r = simulate_baseline(d["closes"], d["highs"], d["lows"])
        baseline_results[asset] = r
        all_pooled_returns.extend(t["pct"] for t in r["trades"])
        print(f"  {asset:16s} trades={r['num_trades']:4d}  return={r['return_pct']:7.1f}%  "
              f"maxdd={r['max_drawdown_pct']:5.1f}%  winrate={r['win_rate_pct']:5.1f}%")

    print(f"\nGepoolte Trade-Returns gesamt: {len(all_pooled_returns)} "
          f"(Basis fuer Monte-Carlo unten)")

    print("\n" + "=" * 70)
    print("2) HEBEL (2x / 3x / 5x)")
    print("=" * 70)
    leverage_results = {lev: {} for lev in (2, 3, 5)}
    for lev in (2, 3, 5):
        print(f"\n--- {lev}x ---")
        for asset in config.UNIVERSE:
            d = klines[asset]
            r = simulate_leverage(d["closes"], d["highs"], d["lows"], leverage=lev)
            leverage_results[lev][asset] = r
            flag = ""
            if r["liquidation_events"] > 0:
                flag += f" LIQUIDATION x{r['liquidation_events']}"
            if r["emergency_halt"]:
                flag += " NOTAUS-SCHWELLE UNTERSCHRITTEN"
            print(f"  {asset:16s} return={r['return_pct']:8.1f}%  maxdd={r['max_drawdown_pct']:5.1f}%"
                  f"{flag}")

    print("\n" + "=" * 70)
    print("3) PYRAMIDING (+8% / +15% Aktivierung)")
    print("=" * 70)
    pyramid_results = {act: {} for act in (0.08, 0.15)}
    for act in (0.08, 0.15):
        print(f"\n--- Aktivierung ab +{act*100:.0f}% ---")
        for asset in config.UNIVERSE:
            d = klines[asset]
            r = simulate_pyramid(d["closes"], d["highs"], d["lows"], activation_pct=act)
            pyramid_results[act][asset] = r
            base = baseline_results[asset]
            diff = r["return_pct"] - base["return_pct"]
            print(f"  {asset:16s} return={r['return_pct']:7.1f}%  (Baseline {base['return_pct']:7.1f}%, "
                  f"Diff {diff:+.1f}pp)  maxdd={r['max_drawdown_pct']:5.1f}%")

    print("\n" + "=" * 70)
    print("4) MARTINGALE - historischer Lauf pro Asset")
    print("=" * 70)
    martingale_hist_results = {}
    for asset in config.UNIVERSE:
        d = klines[asset]
        r = simulate_martingale_historical(d["closes"], d["highs"], d["lows"])
        martingale_hist_results[asset] = r
        wall = " (STIESS AN CASH-GRENZE)" if r["hit_wall"] else ""
        print(f"  {asset:16s} trades={r['num_trades']:4d}  return={r['return_pct']:9.1f}%  "
              f"maxdd={r['max_drawdown_pct']:5.1f}%{wall}")

    print("\n" + "=" * 70)
    print("5) MONTE CARLO: Ruin-Wahrscheinlichkeit (Bootstrap aus echten Trade-Returns)")
    print("=" * 70)
    NUM_PATHS = 5000
    mc_results = {}
    for horizon_name, n_trades in [("kurz (~2-4 Wochen, ~15 Trades)", 15),
                                     ("lang (~6-12 Monate, ~200 Trades)", 200)]:
        print(f"\n--- Horizont: {horizon_name} ---")
        for label, is_mart in [("Fixed-Fractional (aktuelle Live-Logik)", False),
                                 ("Martingale (Verdopplung nach Verlust)", True)]:
            res = monte_carlo_ruin(
                all_pooled_returns, num_trades=n_trades, num_paths=NUM_PATHS,
                base_risk_fraction=config.MAX_RISK_PER_TRADE,
                ruin_fraction=config.EMERGENCY_STOP_EQUITY_FRACTION,
                martingale=is_mart,
            )
            mc_results[(horizon_name, label)] = res
            print(f"  {label:42s} Ruin-Wahrsch.={res['ruin_prob_pct']:5.1f}%  "
                  f"Median-Rendite={res['median_final_return_pct']:+7.1f}%  "
                  f"(P5={res['p5_final_return_pct']:+.0f}% / P95={res['p95_final_return_pct']:+.0f}%)")

    # Alles fuer den Report-Writer sichern
    with open(os.path.join(tempfile.gettempdir(), "analysis_results.json"), "w") as f:
        json.dump({
            "baseline": {a: {k: v for k, v in r.items() if k != "trades"} for a, r in baseline_results.items()},
            "leverage": {str(lev): {a: r for a, r in d.items()} for lev, d in leverage_results.items()},
            "pyramid": {str(act): {a: r for a, r in d.items()} for act, d in pyramid_results.items()},
            "martingale_hist": {a: {k: v for k, v in r.items() if k != "trades"} for a, r in martingale_hist_results.items()},
            "monte_carlo": {f"{h}|{l}": r for (h, l), r in mc_results.items()},
            "pooled_returns_stats": {
                "n": len(all_pooled_returns),
                "win_rate_pct": sum(1 for x in all_pooled_returns if x > 0) / len(all_pooled_returns) * 100,
                "avg_win_pct": statistics.mean([x for x in all_pooled_returns if x > 0]) if any(x > 0 for x in all_pooled_returns) else 0,
                "avg_loss_pct": statistics.mean([x for x in all_pooled_returns if x <= 0]) if any(x <= 0 for x in all_pooled_returns) else 0,
            },
        }, f, indent=2)

    print(f"\nAlle Rohdaten gespeichert: {tempfile.gettempdir()}/analysis_results.json")
    print("Fertig.")


if __name__ == "__main__":
    main()
