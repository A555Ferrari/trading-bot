"""Orchestriert einen Durchlauf: Kurse holen -> Signal -> simulierter Trade -> speichern.

Aufruf: python runner.py
Kann manuell oder per Cron/Loop wiederholt aufgerufen werden.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import config
import data
import strategy
import risk
from portfolio import Portfolio


def _format_price(price: float) -> str:
    """Menschenlesbare Preisdarstellung ohne wissenschaftliche Notation,
    egal ob Bitcoin (~70000) oder ein Cent-Coin (~0.1)."""
    if price >= 1000:
        return f"{price:,.0f}".replace(",", "'")
    if price >= 1:
        return f"{price:.2f}"
    return f"{price:.4f}"


def in_trading_window() -> bool:
    """True, wenn JETZT neue Positionen eröffnet werden dürfen."""
    now = datetime.now(ZoneInfo(config.LOCAL_TZ_NAME))
    return config.TRADING_WINDOW_START_HOUR <= now.hour < config.TRADING_WINDOW_END_HOUR


def run_once() -> list:
    """Führt einen Handels-Check durch. Gibt eine Marktübersicht zurück
    (Preis/RSI/Signal je Asset) - für die Dashboard-Anzeige, verändert
    aber nichts an der eigentlichen Handelslogik.
    """
    portfolio = Portfolio(config.STATE_FILE, config.START_CAPITAL_USD)
    overview = []

    if not portfolio.can_trade():
        print("Notaus/Stopp aktiv: Handel gestoppt. Dashboard/Portfolio-Datei prüfen.")
        return overview

    allow_new_entries = in_trading_window()
    if not allow_new_entries:
        print("Ausserhalb Handelsfenster: keine neuen Positionen, "
              "bestehende werden trotzdem auf Stop-Loss/Take-Profit geprüft.")

    current_prices = {}
    for asset in config.UNIVERSE:
        symbol = config.BINANCE_SYMBOLS[asset]
        try:
            candles = data.fetch_klines(symbol, config.KLINE_INTERVAL, config.KLINE_LOOKBACK)
        except Exception as e:
            print(f"Warnung: Konnte Kurse für {asset} nicht laden ({e}), überspringe.")
            overview.append({"asset": asset, "error": str(e)})
            continue

        closes = [c["close"] for c in candles]
        current_price = closes[-1]
        current_prices[asset] = current_price

        # Zuerst offene Positionen auf Stop-Loss/Take-Profit/Trailing-Stop prüfen
        exits = portfolio.check_exits(
            {asset: current_price},
            trailing_activation_pct=config.TRAILING_STOP_ACTIVATION_PCT,
            trailing_stop_pct=config.TRAILING_STOP_PCT,
        )
        for trade in exits:
            print(f"SELL {trade.asset}: {trade.quantity:.6f} @ {trade.price:.2f} "
                  f"({trade.reason}), Cash danach: {trade.cash_after:.2f} USD")

        signal = strategy.generate_signal(
            closes,
            config.FAST_MA,
            config.SLOW_MA,
            config.RSI_PERIOD,
            config.RSI_OVERBOUGHT,
            config.RSI_OVERSOLD,
        )

        try:
            fast_ma = strategy.simple_moving_average(closes, config.FAST_MA)
            slow_ma = strategy.simple_moving_average(closes, config.SLOW_MA)
            rsi_val = strategy.rsi(closes, config.RSI_PERIOD)
            ma_diff_pct = (fast_ma - slow_ma) / slow_ma * 100
        except ValueError:
            rsi_val = None
            ma_diff_pct = None

        overview.append({
            "asset": asset,
            "price": current_price,
            "price_display": _format_price(current_price),
            "ma_diff_pct": ma_diff_pct,
            "rsi": rsi_val,
            "signal": signal,
            "has_position": asset in portfolio.state.positions,
        })

        if config.PYRAMID_ENABLED and asset in portfolio.state.positions and signal != "SELL" and rsi_val is not None:
            trade = portfolio.try_pyramid(
                asset, current_price, rsi_val,
                config.PYRAMID_ACTIVATION_PCT, config.PYRAMID_MAX_TRANCHES,
                config.RSI_OVERBOUGHT, config.STOP_LOSS_PCT, config.TAKE_PROFIT_PCT,
                config.MAX_RISK_PER_TRADE,
            )
            if trade:
                print(f"PYRAMID {trade.asset}: +{trade.quantity:.6f} @ {trade.price:.2f}, "
                      f"neuer Ø-Einstieg, Cash danach: {trade.cash_after:.2f} USD")

        if signal == "BUY" and allow_new_entries:
            spend = risk.position_size(portfolio.state.cash, config.MAX_RISK_PER_TRADE)
            trade = portfolio.buy(
                asset, current_price, spend,
                config.STOP_LOSS_PCT, config.TAKE_PROFIT_PCT, "MA_CROSSOVER",
            )
            if trade:
                print(f"BUY {trade.asset}: {trade.quantity:.6f} @ {trade.price:.2f}, "
                      f"Cash danach: {trade.cash_after:.2f} USD")
        elif signal == "SELL" and asset in portfolio.state.positions:
            trade = portfolio.sell(asset, current_price, "SIGNAL")
            if trade:
                print(f"SELL {trade.asset}: {trade.quantity:.6f} @ {trade.price:.2f} "
                      f"(SIGNAL), Cash danach: {trade.cash_after:.2f} USD")

    if current_prices:
        halted = portfolio.check_emergency_stop(current_prices, config.EMERGENCY_STOP_EQUITY_FRACTION)
        portfolio.record_equity_point(current_prices)
        if halted:
            print("NOTAUS ausgelöst: Kapital unter Sicherheitsschwelle gefallen. Handel gestoppt.")

    portfolio.save()

    equity = portfolio.equity(current_prices) if current_prices else portfolio.state.cash
    print(f"\nAktuelles Kapital: {equity:.2f} USD "
          f"({equity / config.CHF_TO_USD_RATE:.2f} CHF-Gegenwert)")

    return overview


if __name__ == "__main__":
    run_once()
