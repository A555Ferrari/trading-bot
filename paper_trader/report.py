"""Zeigt Equity-Kurve, Trade-Historie und Kennzahlen an.

Aufruf: python report.py
"""

from __future__ import annotations

import config
from portfolio import Portfolio
from metrics import max_drawdown, win_rate, total_fees_paid


def main() -> None:
    portfolio = Portfolio(config.STATE_FILE, config.START_CAPITAL_USD)
    state = portfolio.state

    print("=== Paper-Trading Report ===\n")
    print(f"Start-Kapital:     {config.START_CAPITAL_USD:.2f} USD "
          f"({config.START_CAPITAL_CHF:.2f} CHF)")
    print(f"Aktueller Cash:    {state.cash:.2f} USD")
    print(f"Offene Positionen: {len(state.positions)}")
    for asset, pos in state.positions.items():
        print(f"  - {asset}: {pos.quantity:.6f} @ Einstieg {pos.entry_price:.2f} "
              f"(SL {pos.stop_loss:.2f} / TP {pos.take_profit:.2f})")

    fees = total_fees_paid(state.trades, config.TAKER_FEE_PCT)

    if state.equity_curve:
        latest_equity = state.equity_curve[-1]["equity"]
        pct_change = (latest_equity / config.START_CAPITAL_USD - 1) * 100
        net_equity = latest_equity - fees
        net_pct_change = (net_equity / config.START_CAPITAL_USD - 1) * 100
        print(f"\nLetztes Equity (brutto):  {latest_equity:.2f} USD ({pct_change:+.1f}% seit Start)")
        print(f"Simulierte Gebühren:      -{fees:.4f} USD (bei {config.TAKER_FEE_PCT*100:.2f}% pro Trade-Seite)")
        print(f"Letztes Equity (netto):   {net_equity:.2f} USD ({net_pct_change:+.1f}% seit Start)")
        print(f"Max. Drawdown:            {max_drawdown(state.equity_curve) * 100:.1f}%")

    print(f"Trefferquote:      {win_rate(state.trades) * 100:.1f}%")
    print(f"Anzahl Trades:     {len(state.trades)}")
    print(f"Notaus aktiv:      {'JA' if state.halted else 'nein'}")

    if state.trades:
        print("\n--- Letzte Trades ---")
        for t in state.trades[-10:]:
            print(f"{t.timestamp}  {t.side:4s} {t.asset:10s} "
                  f"{t.quantity:.6f} @ {t.price:.2f}  ({t.reason})")


if __name__ == "__main__":
    main()
