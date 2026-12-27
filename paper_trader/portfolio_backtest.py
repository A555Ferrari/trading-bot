"""Portfolio-weiter Backtest: alle 16 Assets teilen sich EIN Cash-Konto,
genau wie live (runner.run_once() iteriert ueber config.UNIVERSE und
zieht/schreibt denselben Portfolio-Zustand). Alle bisherigen Backtests in
diesem Projekt (backtest.py, analysis_hebel_pyramide_martingale.py,
pyramid_deep_analysis.py) simulieren dagegen jedes Asset ISOLIERT mit
eigenem vollem Startkapital - das bildet NICHT ab, dass am 2026-09-24 neun
Positionen quasi gleichzeitig eroeffnet wurden, weil viele Krypto-Assets
stark korreliert sind und ihr Crossover-Signal fast zeitgleich ausloesen.

Testet eine Obergrenze fuer gleichzeitig offene Positionen (None/3/4/5/6)
gegen dieses geteilte Cash-Modell, ueber zwei Zeitfenster (~208T / ~416T).

Reine Analyse-Datei. Veraendert nichts an config.py, portfolio.py,
runner.py, dashboard.py, Docker-Files oder data/portfolio_state.json.

Aufruf: .venv/bin/python portfolio_backtest.py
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
from portfolio import Portfolio
from metrics import max_drawdown, win_rate

MIN_WINDOW = max(config.SLOW_MA, config.RSI_PERIOD) + 2
SIGNAL_WINDOW = MIN_WINDOW + 8  # kleiner fester Ausschnitt fuer generate_signal() - siehe unten
CACHE_DIR = tempfile.gettempdir()


def _cache_path(num_candles: int) -> str:
    return os.path.join(CACHE_DIR, f"portfolio_backtest_klines_{num_candles}.json")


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
            "open_time": [c["open_time"] for c in candles],
            "closes": [c["close"] for c in candles],
        }
        print(f"  {asset:16s} {len(candles):5d} Kerzen ({time.time()-t0:.1f}s)")

    with open(path, "w") as f:
        json.dump({"num_candles": num_candles, "data": out}, f)
    return out


def align_klines(klines: dict) -> tuple[dict, int]:
    """Schneidet alle Assets auf die gemeinsame Mindestlaenge zurecht
    (von hinten/aktuell ausgerichtet), fuer den Fall dass ein Asset
    kuerzere Historie hat (z.B. neuere Listings)."""
    lengths = {a: len(d["closes"]) for a, d in klines.items()}
    min_len = min(lengths.values())
    max_len = max(lengths.values())
    if min_len != max_len:
        print(f"  WARNUNG: unterschiedliche Kerzenlaengen {lengths} - kuerze auf min={min_len}")
    aligned = {}
    for a, d in klines.items():
        aligned[a] = {
            "open_time": d["open_time"][-min_len:],
            "closes": d["closes"][-min_len:],
        }
    # Ausrichtungs-Check: letzte open_time sollte fuer alle Assets nahe beieinander liegen
    last_times = {a: d["open_time"][-1] for a, d in aligned.items()}
    spread_ms = max(last_times.values()) - min(last_times.values())
    print(f"  Ausrichtungs-Check: Spread letzter open_time ueber alle Assets = {spread_ms/1000/60:.1f} Min "
          f"({'OK' if spread_ms < 60*60*1000 else 'ACHTUNG - grosse Abweichung!'})")
    return aligned, min_len


def simulate(klines: dict, num_candles: int, max_positions: int | None) -> dict:
    portfolio = Portfolio(os.path.join(tempfile.gettempdir(), f"pbt_{os.getpid()}_{time.time_ns()}.json"),
                           config.START_CAPITAL_USD)
    max_concurrent = 0
    skipped_due_to_cap = 0
    current_prices = {}

    for i in range(MIN_WINDOW, num_candles):
        for asset in config.UNIVERSE:
            closes_full = klines[asset]["closes"]
            # Kleiner fester Ausschnitt statt closes_full[:i+1] - generate_signal()
            # braucht nur die letzten max(SLOW_MA,RSI_PERIOD)+2 Werte (rein
            # tail-basiert), ein wachsender Slice waere O(i) und macht die
            # Simulation bei 20000 Kerzen quadratisch langsam.
            start = max(0, i + 1 - SIGNAL_WINDOW)
            window = closes_full[start:i + 1]
            price = window[-1]
            current_prices[asset] = price

            exits = portfolio.check_exits({asset: price}, trailing_activation_pct=0.0, trailing_stop_pct=0.0)

            signal = strategy.generate_signal(
                window, config.FAST_MA, config.SLOW_MA, config.RSI_PERIOD,
                config.RSI_OVERBOUGHT, config.RSI_OVERSOLD,
            )

            if config.PYRAMID_ENABLED and asset in portfolio.state.positions and signal != "SELL":
                try:
                    rsi_val = strategy.rsi(window, config.RSI_PERIOD)
                except ValueError:
                    rsi_val = None
                if rsi_val is not None:
                    portfolio.try_pyramid(
                        asset, price, rsi_val,
                        config.PYRAMID_ACTIVATION_PCT, config.PYRAMID_MAX_TRANCHES,
                        config.RSI_OVERBOUGHT, config.STOP_LOSS_PCT, config.TAKE_PROFIT_PCT,
                        config.MAX_RISK_PER_TRADE,
                    )

            if signal == "BUY" and asset not in portfolio.state.positions:
                if max_positions is not None and len(portfolio.state.positions) >= max_positions:
                    skipped_due_to_cap += 1
                else:
                    spend = risk.position_size(portfolio.state.cash, config.MAX_RISK_PER_TRADE)
                    portfolio.buy(asset, price, spend, config.STOP_LOSS_PCT, config.TAKE_PROFIT_PCT, "MA_CROSSOVER")
            elif signal == "SELL" and asset in portfolio.state.positions:
                portfolio.sell(asset, price, "SIGNAL")

        max_concurrent = max(max_concurrent, len(portfolio.state.positions))
        portfolio.record_equity_point(current_prices)

    final_equity = portfolio.equity(current_prices)
    return {
        "return_pct": (final_equity / config.START_CAPITAL_USD - 1) * 100,
        "max_drawdown_pct": max_drawdown(portfolio.state.equity_curve) * 100,
        "num_trades": len(portfolio.state.trades),
        "win_rate_pct": win_rate(portfolio.state.trades) * 100,
        "max_concurrent_positions": max_concurrent,
        "skipped_due_to_cap": skipped_due_to_cap,
    }


def main():
    results = {}
    for num_candles, label in [(10000, "208T"), (20000, "416T")]:
        print("=" * 70)
        print(f"Fenster {label} ({num_candles} Kerzen)")
        raw = load_klines(num_candles)
        aligned, actual_len = align_klines(raw)

        for cap in [None, 3, 4, 5, 6]:
            t0 = time.time()
            r = simulate(aligned, actual_len, cap)
            cap_label = "unbegrenzt" if cap is None else str(cap)
            print(f"  Cap={cap_label:10s}  Rendite={r['return_pct']:7.1f}%  "
                  f"MaxDD={r['max_drawdown_pct']:5.1f}%  Trades={r['num_trades']:4d}  "
                  f"Trefferq={r['win_rate_pct']:5.1f}%  MaxGleichzeitig={r['max_concurrent_positions']:2d}  "
                  f"Uebersprungen={r['skipped_due_to_cap']:4d}  ({time.time()-t0:.1f}s)")
            results[(label, cap)] = r

    out_path = os.path.join(tempfile.gettempdir(), "portfolio_backtest_results.json")
    with open(out_path, "w") as f:
        json.dump({f"{k[0]}_{k[1]}": v for k, v in results.items()}, f, indent=2, default=str)
    print("\nFertig. Rohdaten in", out_path)
    return results


if __name__ == "__main__":
    main()
