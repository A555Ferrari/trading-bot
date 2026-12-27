# Trading-Bot, abgeschaltet

Ich wollte einen Bot, der für mich mit Krypto handelt. Er lief ab September 2026 auf meinem Server, alle 15 Minuten, mit 10 Franken Spielgeld. Im Dezember habe ich ihn stillgelegt.

Echtes Geld war nie drin. Zum Glück, wie man gleich sieht.

## Was er gemacht hat

Alle 15 Minuten Kurse holen, zwei gleitende Durchschnitte vergleichen, den RSI prüfen und dann kaufen, verkaufen oder nichts tun. Dazu feste Grenzen: höchstens 30 % des freien Geldes pro Kauf, automatischer Verkauf bei Verlust und bei Gewinn. Das alles in Python, mit einem kleinen Dashboard in Flask, verpackt in Docker.

Keine KI entscheidet hier etwas. Es ist reine Mathematik.

## Drei Ideen, die gut klangen

Ich wollte mehr rausholen. Also habe ich es durchgerechnet, bevor ich es eingebaut habe.

| Idee | Klingt nach | Was herauskam |
|---|---|---|
| **Nach Verlust verdoppeln** | «Irgendwann gewinnt man ja» | In der Simulation hatte ich nach rund 200 Trades in **50 % der Fälle Schulden** |
| **Hebel** | Gleiche Arbeit, mehr Gewinn | Das Risiko wächst genauso mit. Fällt mein Server nachts aus, passt niemand auf. |
| **Bei Gewinn nachkaufen** | Vernünftig | Half ein wenig. Als Einziges eingebaut. |

Das Gemeine am Verdoppeln: Im mittleren Fall sieht es super aus. Den Ruin sieht man erst, wenn man tausende Durchläufe rechnet.

## Der Test, der alles geändert hat

Zuerst habe ich jede Währung einzeln getestet. Der grösste Rückgang lag meistens zwischen 6 und 18 %. Sah gut aus.

Dann hat der Bot an einem einzigen Tag neun Positionen fast gleichzeitig eröffnet. Da wurde mir klar: Das sind keine 16 verschiedenen Wetten. Das ist eine grosse Wette auf Krypto.

Also habe ich alles nochmals getestet, diesmal mit einem gemeinsamen Konto:

| Zeitraum | Rendite | Grösster Rückgang |
|---|---|---|
| 208 Tage, meist steigende Kurse | +96,8 % | 12,6 % |
| 416 Tage, mit Einbruch | +7,7 % | **55,8 %** |

Gleicher Bot, gleiche Regeln. Nur ein ehrlicherer Zeitraum. Gebühren sind in diesen Zahlen nicht einmal eingerechnet.

## Warum er aus ist

Zwei Ableger auf einem Raspberry Pi habe ich im November entfernt, weil sie nicht profitabel waren. Im Dezember kam auch dieser hier weg. Vielleicht kommt er einmal zurück, geplant ist nichts.

## Was ich mitnehme

- Ein guter Backtest beweist wenig, wenn der Zeitraum nett war.
- Zuerst fragen, wie viel man verlieren kann. Erst danach, wie viel man gewinnt.
- Ein Programm, das auf Geld aufpasst, darf nicht auf einem Gerät laufen, das einschläft. Meins lief anfangs auf dem MacBook. Deckel zu, Bot weg.
- Eine Idee zu verwerfen, ist auch ein Ergebnis.

## Selber anschauen

```
docker compose up -d --build
```

Danach läuft das Dashboard auf Port 8088. Die Kurse kommen von der öffentlichen Binance-Schnittstelle. Alle Zahlen und Rechenwege stehen in der [ausführlichen Analyse](docs/analyse.md).

| Datei | Inhalt |
|---|---|
| `paper_trader/strategy.py` | Kauf- und Verkaufssignale |
| `paper_trader/portfolio.py` | Spielgeld-Konto, Käufe, Verkäufe |
| `paper_trader/backtest.py` | Test pro Währung |
| `paper_trader/portfolio_backtest.py` | Test mit gemeinsamem Konto |
| `paper_trader/analysis_hebel_pyramide_martingale.py` | Hebel, Nachkaufen, Verdoppeln |

Code und Analyse sind zusammen mit Claude entstanden. Das hier ist ein Lernprojekt und keine Anlageberatung.
