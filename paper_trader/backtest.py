"""Backtest der Strategie auf historischen Binance-Daten.

Simuliert exakt dieselbe Signal-/Risiko-Logik wie der Live-Bot, aber
candle-für-candle über die Vergangenheit statt in Echtzeit. Nutzt eine
eigene, temporäre Portfolio-Datei je Asset — rührt den echten Live-Stand
(data/portfolio_state.json) nicht an.

Aufruf: python backtest.py
"""

from __future__ import annotations

import os
import tempfile

import config
import data
import strategy
import risk
from portfolio import Portfolio
from metrics import max_drawdown, win_rate


def backtest_asset(asset: str, symbol: str, num_candles: int = 5000) -> dict:
    if num_candles > 1000:
        candles = data.fetch_extended_klines(symbol, config.KLINE_INTERVAL, num_candles)
    else:
        candles = data.fetch_klines(symbol, config.KLINE_INTERVAL, num_candles)
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]

    state_path = os.path.join(tempfile.gettempdir(), f"backtest_{asset}.json")
    if os.path.exists(state_path):
        os.remove(state_path)
    portfolio = Portfolio(state_path, config.START_CAPITAL_USD)

    min_window = max(config.SLOW_MA, config.RSI_PERIOD) + 2

    for i in range(min_window, len(closes)):
        window = closes[: i + 1]
        price = closes[i]

        # Exits zuerst prüfen, mit Intrabar High/Low für realistischere Trigger
        if asset in portfolio.state.positions:
            pos = portfolio.state.positions[asset]
            pos.highest_price = max(pos.highest_price, highs[i])

            effective_stop = pos.stop_loss
            exit_reason = "STOP_LOSS"
            if config.TRAILING_STOP_ACTIVATION_PCT > 0 and pos.highest_price >= pos.entry_price * (1 + config.TRAILING_STOP_ACTIVATION_PCT):
                trailing_level = pos.highest_price * (1 - config.TRAILING_STOP_PCT)
                if trailing_level > effective_stop:
                    effective_stop = trailing_level
                    exit_reason = "TRAILING_STOP"

            if lows[i] <= effective_stop:
                portfolio.sell(asset, effective_stop, exit_reason)
            elif highs[i] >= pos.take_profit:
                portfolio.sell(asset, pos.take_profit, "TAKE_PROFIT")

        signal = strategy.generate_signal(
            window,
            config.FAST_MA,
            config.SLOW_MA,
            config.RSI_PERIOD,
            config.RSI_OVERBOUGHT,
            config.RSI_OVERSOLD,
        )

        if signal == "BUY" and asset not in portfolio.state.positions:
            spend = risk.position_size(portfolio.state.cash, config.MAX_RISK_PER_TRADE)
            portfolio.buy(asset, price, spend, config.STOP_LOSS_PCT,
                          config.TAKE_PROFIT_PCT, "MA_CROSSOVER")
        elif signal == "SELL" and asset in portfolio.state.positions:
            portfolio.sell(asset, price, "SIGNAL")

        portfolio.record_equity_point({asset: price})

    final_price = closes[-1]
    final_equity = portfolio.equity({asset: final_price})
    result = {
        "asset": asset,
        "num_candles": len(closes),
        "start_equity": config.START_CAPITAL_USD,
        "final_equity": final_equity,
        "return_pct": (final_equity / config.START_CAPITAL_USD - 1) * 100,
        "num_trades": len(portfolio.state.trades),
        "max_drawdown_pct": max_drawdown(portfolio.state.equity_curve) * 100,
        "win_rate_pct": win_rate(portfolio.state.trades) * 100,
        "buy_hold_return_pct": (closes[-1] / closes[min_window] - 1) * 100,
    }
    if os.path.exists(state_path):
        os.remove(state_path)
    return result


def main() -> None:
    print("=== Backtest (letzte ~5000 Stunden-Kerzen, ca. 208 Tage) ===\n")
    print(f"{'Asset':10s} {'Trades':>7s} {'Strategie':>10s} {'Buy&Hold':>10s} "
          f"{'MaxDD':>7s} {'Trefferq.':>10s}")

    for asset, symbol in config.BINANCE_SYMBOLS.items():
        try:
            r = backtest_asset(asset, symbol, num_candles=5000)
        except Exception as e:
            print(f"{asset}: Fehler beim Backtest ({e})")
            continue
        print(f"{r['asset']:10s} {r['num_trades']:7d} "
              f"{r['return_pct']:9.1f}% {r['buy_hold_return_pct']:9.1f}% "
              f"{r['max_drawdown_pct']:6.1f}% {r['win_rate_pct']:9.1f}%")

    print("\nHinweis: 'Strategie' = Rendite mit MA-Crossover+RSI und Risiko-Limits,")
    print("'Buy&Hold' = Rendite, hätte man am selben Startpunkt einfach gekauft und")
    print("gehalten. Vergangenheit ist keine Garantie für die Zukunft.")


if __name__ == "__main__":
    main()
