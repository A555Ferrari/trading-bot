"""Zentrale Einstellungen für den Paper-Trading-Bot.

Alles hier ist bewusst konservativ und ohne Hebel/Margin gedacht.
"""

import os

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Startkapital in CHF (wird in USD-Gegenwert umgerechnet für den Handel,
# da die Kurs-APIs in USD/USDT notieren).
START_CAPITAL_CHF = 10.0
CHF_TO_USD_RATE = 1.10  # grober Fixwert; für ein Spielprojekt ausreichend genau

START_CAPITAL_USD = round(START_CAPITAL_CHF * CHF_TO_USD_RATE, 2)

# Handelbares Universum: liquide, grosse Coins (kein Leverage, kein Margin)
# Ausgelassen (negativ oder zu hoher Drawdown im Backtest, ~208 Tage):
# Dogecoin, Polkadot, Litecoin, Toncoin, Polygon, Aptos, Sei, Cosmos,
# Internet Computer, Arbitrum (Drawdown 17.6% trotz positiver Rendite).
UNIVERSE = ["bitcoin", "ethereum", "solana", "binancecoin", "ripple",
            "cardano", "avalanche", "chainlink",
            "uniswap", "nearprotocol", "stellar",
            "sui", "filecoin", "aave", "tron", "injective"]

# Binance-Symbole (für Kursdaten/Candles), passend zu UNIVERSE
BINANCE_SYMBOLS = {
    "bitcoin": "BTCUSDT",
    "ethereum": "ETHUSDT",
    "solana": "SOLUSDT",
    "binancecoin": "BNBUSDT",
    "ripple": "XRPUSDT",
    "cardano": "ADAUSDT",
    "avalanche": "AVAXUSDT",
    "chainlink": "LINKUSDT",
    "uniswap": "UNIUSDT",
    "nearprotocol": "NEARUSDT",
    "stellar": "XLMUSDT",
    "sui": "SUIUSDT",
    "filecoin": "FILUSDT",
    "aave": "AAVEUSDT",
    "tron": "TRXUSDT",
    "injective": "INJUSDT",
}

# Strategie-Parameter (einfacher MA-Crossover + RSI-Filter)
# 20/50 statt 10/30: auf 1h-Kerzen deutlich weniger Fehlsignale/Whipsaws
# (im Backtest bestätigt, siehe backtest.py).
FAST_MA = 20
SLOW_MA = 50
RSI_PERIOD = 14
RSI_OVERBOUGHT = 70
RSI_OVERSOLD = 30

# Risiko-Limits
# 30% statt 20%: mehr sichtbare Bewegung bei Papergeld, absolute Betraege
# bleiben bei 10 CHF Kapital trotzdem winzig. Bei mehr Assets im Universum
# begrenzt sich das ausserdem selbst - Cash reicht nur für wenige
# gleichzeitige Positionen (siehe portfolio.buy: nie mehr als vorhanden).
MAX_RISK_PER_TRADE = 0.30
STOP_LOSS_PCT = 0.10           # 10% Stop-Loss unter Einstieg
TAKE_PROFIT_PCT = 0.25         # 25% Take-Profit über Einstieg (Trend mehr Raum geben)

# Trailing-Stop: sichert Zwischengewinne, statt sie beim (verzögerten)
# Crossover-Exit komplett wieder herzugeben. Idee entstand aus den
# AVAX/LINK-Trades vom 14./15.09. (beide liefen bis +5%, gaben fast alles
# wieder ab) - im Backtest über alle 11 Assets (~208 Tage) aber NICHT
# robust bestätigt: 5%/5% war klar schlechter (91% vs. 126% Summenrendite),
# 10%/8% nur marginal besser (127%) und das fast nur wegen eines einzelnen
# Assets (NEAR) - eher Zufall als echter Vorteil. Deshalb bewusst
# deaktiviert (0 = aus), Code bleibt für spätere sauberere Tests erhalten.
TRAILING_STOP_ACTIVATION_PCT = 0.0
TRAILING_STOP_PCT = 0.0
EMERGENCY_STOP_EQUITY_FRACTION = 0.30  # Notaus, wenn Kapital unter 30% vom Start fällt

# Pyramiding: Nachkaufen NUR bei bereits gewinnender Position (nicht bei
# Verlust - kein Martingale-Muster, keine Eskalation). Backtest-validiert
# über zwei unabhängige Zeitfenster (~208 und ~416 Tage), 11-13 von 16
# Assets verbessert, kein Einzel-Ausreisser trägt das Ergebnis. Siehe
# docs/analyse.md für die volle Analyse.
PYRAMID_ENABLED = True
PYRAMID_ACTIVATION_PCT = 0.10   # ab +10% unrealisiertem Gewinn nachlegen
PYRAMID_MAX_TRANCHES = 1        # max. 1 Zusatz-Tranche - 2 war im Test schlechter

# Gebühren-Simulation (nur für die Anzeige, verändert nicht den simulierten
# Handel selbst): typische Binance-Spot-Taker-Gebühr ohne BNB-Rabatt.
# Wird auf jeden BUY und jeden SELL angewendet (Round-Trip = 2x).
TAKER_FEE_PCT = 0.001  # 0.1% pro Trade-Seite

# Kein Martingale: Positionsgrösse hängt NIE von vorherigen Verlusten ab,
# nur vom aktuellen Kapitalstand (fixed-fractional sizing).

# Persistenz
STATE_FILE = os.path.join(PROJECT_ROOT, "data", "portfolio_state.json")

# Candle-Interval für Kursabruf
# 30min statt 1h: reagiert schneller auf Kursbewegungen, ohne die
# Fehlsignal-Quote wie bei 15min (siehe Backtest-Vergleich in der Historie).
KLINE_INTERVAL = "30m"
KLINE_LOOKBACK = 150  # Anzahl Candles für Indikatorberechnung

# Automatisierung / Dashboard (nur relevant im Docker-Betrieb)
# 15 Min: Signal selbst ändert sich nur mit neuen 1h-Kerzen, aber Stop-Loss/
# Take-Profit sollen zeitnah reagieren können, nicht erst nach Stunden.
RUN_INTERVAL_HOURS = float(os.environ.get("RUN_INTERVAL_HOURS", 0.25))
DASHBOARD_PORT = int(os.environ.get("DASHBOARD_PORT", 8088))

# Handelsfenster: ausserhalb dieser Stunden werden keine NEUEN Positionen
# eröffnet (z.B. wenn der Server nachts abgeschaltet wird). Bestehende
# Positionen bleiben davon unberührt und werden weiterhin ganz normal per
# Stop-Loss/Take-Profit abgesichert, wann immer der Bot läuft.
#
# Bewusst KEIN Zwangsverkauf zum Fenster-Ende: bei Papergeld gibt es kein
# echtes Risiko, eine offene Position "über Nacht" zu halten, und ein
# Zwangsverkauf würde nur künstliche Verluste erzeugen, wenn eine Position
# gerade im Minus steht, aber am nächsten Morgen wieder drehen könnte.
# Bei echtem Geld müsste man stattdessen eine Stop-Loss-Order direkt bei
# der Börse setzen (die auch ohne laufenden Bot greift) statt hierüber.
TRADING_WINDOW_START_HOUR = int(os.environ.get("TRADING_WINDOW_START_HOUR", 7))
TRADING_WINDOW_END_HOUR = int(os.environ.get("TRADING_WINDOW_END_HOUR", 22))
LOCAL_TZ_NAME = os.environ.get("LOCAL_TZ", "Europe/Zurich")
