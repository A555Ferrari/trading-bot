# Der zweite Bot (Raspberry Pi)

**Deutsch** | [English](README.en.md)

Handelt nur mit Spielgeld. Er lief vom 20. bis 27. November 2026 in vier Varianten auf einem Raspberry Pi 1. Warum er abgeschaltet ist, steht in der [Hauptseite](../README.md).

| Datei | Inhalt |
|---|---|
| `bot/main.py` | Hauptschleife: Kurse holen, verpasste Kerzen nachholen, handeln |
| `bot/strategy.py` | Kauf- und Verkaufssignale |
| `bot/risk.py` | Grösse pro Kauf, Tageslimit, Notbremse |
| `bot/backtest.py` | Test mit alten Kursen, mit Gebühren |
| `bot/montecarlo.py` | Reihenfolge der Trades 5000-mal mischen |
| `bot/research_*.py` | Suche nach besseren Strategien |
| `variants/` | Einstellungen der Varianten |
| `tests/` | 114 Tests, auch für Internet- und Stromausfall |

Ausprobieren:

```
python3 -m unittest discover -s tests
python3 -m bot.backtest --markets spot --strategies sma_trend --interval 240 --years 5.5 --fixed
```

Der Code enthält auch einen Teil für echte Aufträge an der Börse. Der wurde **nie an der Börse getestet** und nie benutzt.
