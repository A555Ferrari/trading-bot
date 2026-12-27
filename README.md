# Trading-Bot, abgeschaltet

Ich wollte einen Bot, der für mich mit Krypto handelt. Von September bis Dezember 2026 habe ich gebaut, getestet und verworfen. Gefunden habe ich keine Strategie, die sich lohnt.

Es war immer nur Spielgeld.

## In Kürze

| | |
|---|---|
| **Zwei Bots** | Einer auf dem Server mit 16 Währungen, einer auf einem Raspberry Pi in vier Varianten |
| **Getestet mit** | Kursen ab 2018, davon rund drei Jahre (ab 2023) als Prüfung mit unbekannten Daten |
| **Schnelles Handeln** | Verliert. Im Mittel 15 % pro Jahr. |
| **Langsames Handeln** | Im Test im Plus, aber mit 250 Franken nur etwa 3 Franken pro Monat |
| **Ergebnis** | Abgeschaltet |

## Wie ich gesucht habe

Eine Strategie zu finden, die in der Vergangenheit gut aussah, ist leicht. Man probiert so lange, bis eine passt. Ob sie auch morgen funktioniert, ist die eigentliche Frage. Darum gab es mehrere Stufen:

1. **Mit alten Kursen durchspielen.** Der Bot läuft durch die Vergangenheit, als wäre es live. Der zweite Bot rechnet dabei Gebühren und schlechtere Kaufpreise mit ein.
2. **Lernen und Prüfen trennen.** Ausgewählt wurde mit den Jahren 2018 bis 2022. Gezählt hat nur, was die Strategie danach ab 2023 machte, mit Daten, die sie noch nie gesehen hatte.
3. **Gegen den Zufall antreten.** Ist sie besser, als wenn man zufällig kauft? Eine frühere Lieblingsstrategie schaffte das nicht zuverlässig und flog raus.
4. **Monte-Carlo-Test.** Dieselben Trades, 5000-mal in anderer Reihenfolge. So sieht man, ob ein gutes Ergebnis nur Glück war und wie tief es im schlechten Fall runtergeht.
5. **Absichtlich schlechter machen.** Doppelte Gebühren, schlechtere Preise, andere Einstellungen. Bricht dann alles zusammen, war es keine gute Strategie.

## Was herauskam

| Idee | Klingt nach | Was herauskam |
|---|---|---|
| **Schnell handeln** (Stundenkurse, zweifacher Hebel) | Viele kleine Gewinne | 2018 bis 2022 sehr gut, ab 2023 im Mittel **15 % Verlust pro Jahr**. Nur 29 von 126 Varianten im Plus. |
| **Nach Verlust verdoppeln** | «Irgendwann gewinnt man ja» | Nach rund 200 Trades in **50 % der Fälle Schulden** |
| **Hebel** | Gleiche Arbeit, mehr Gewinn | Das Risiko wächst genauso mit |
| **Bei Gewinn nachkaufen** | Vernünftig | Half ein wenig |
| **Langsam dem Trend folgen** (Bitcoin und Ether) | Langweilig | Rund 14 % pro Jahr im Test, grösster Rückgang 11 % |

Das Gemeine am Verdoppeln: Im mittleren Fall sieht es super aus. Den Ruin sieht man erst, wenn man tausende Durchläufe rechnet.

### Und warum läuft die letzte dann nicht?

- **Es bleibt nichts übrig.** 14 % auf 250 Franken sind etwa 3 Franken im Monat, vor dem Strom. Mein Ziel waren 50. Das wären rund 240 % pro Jahr gewesen, und das schafft keine ehrliche Strategie.
- **Die Zahl ist zu schön.** Bitcoin und Ether sind im Nachhinein die Gewinner. Mit 14 Währungen einzeln getestet, blieben im Mittel noch 3,5 % pro Jahr.
- **Bitcoin einfach behalten** brachte von 2017 bis 2026 ungefähr gleich viel, allerdings mit Einbrüchen von über 75 %.

## Der Test, der mir die Augen geöffnet hat

Beim ersten Bot habe ich jede Währung einzeln getestet. Der grösste Rückgang lag meistens zwischen 6 und 18 %. Sah gut aus.

Dann hat er an einem einzigen Tag neun Positionen fast gleichzeitig eröffnet. Das waren keine 16 verschiedenen Wetten. Das war eine grosse Wette auf Krypto. Also nochmals, diesmal mit einem gemeinsamen Konto:

| Zeitraum | Rendite | Grösster Rückgang |
|---|---|---|
| 208 Tage, meist steigende Kurse | +96,8 % | 12,6 % |
| 416 Tage, mit Einbruch | +7,7 % | **55,8 %** |

Gleicher Bot, gleiche Regeln, nur ein längerer Zeitraum. Gebühren sind hier noch nicht eingerechnet.

## Was, wenn der Strom ausfällt?

Der erste Bot lief anfangs auf dem MacBook. Deckel zu, Bot weg. Mit echtem Geld kann das teuer werden: Der Kurs fällt, und niemand verkauft. Beim zweiten Bot war das deshalb von Anfang an eingeplant.

| Was passiert | Was der Bot macht | Warum |
|---|---|---|
| **Internet weg** | Er läuft weiter und versucht es immer wieder. Gehandelt wird erst mit frischen Kursen. | Mit alten Preisen zu handeln ist schlimmer als gar nicht |
| **Strom weg** | Jede Änderung ist sofort fest gespeichert. Nach dem Einschalten startet er von selbst. | Sonst weiss er nicht mehr, was er besitzt |
| **Er war länger weg** | Er geht jede verpasste Kerze der Reihe nach durch und holt nötige Verkäufe nach. Verpasste Käufe holt er **nicht** nach. | Ein Kaufsignal von vor Stunden gilt nicht mehr |
| **Komische Kurse** | Zählt nur abgeschlossene Kerzen und kauft nicht, wenn der Preis mehr als 3 % abweicht | Ein kurzer Ausschlag soll ihn nicht täuschen |
| **Er verliert zu viel** | Tageslimit und Notbremse: Er verkauft alles und bleibt aus, bis ich ihn freigebe | Er soll nicht versuchen, Verluste zurückzuholen |

Für echtes Geld war zusätzlich geplant, den Notverkauf direkt bei der Börse zu hinterlegen. Der greift auch, wenn bei mir alles aus ist. So weit kam es nie.

**In echt passiert:** Am 23. November war nachts rund zehn Minuten kein Internet da. Alle vier Bots schrieben Fehler ins Protokoll und liefen danach normal weiter. Den Stromausfall prüfen automatische Tests, 114 sind es insgesamt.

## Das ehrliche Ende

In der einen Woche auf dem Raspberry Pi haben die vier Varianten zusammen **keinen einzigen Trade** gemacht. Kein Fehler, es kam einfach kein Signal. Mit so langsamen Strategien bräuchte man Jahre, um live etwas zu beweisen. Zusammen mit den 3 Franken im Monat war die Sache für mich klar.

## Was ich mitnehme

- Ein guter Test beweist wenig, wenn der Zeitraum nett war.
- Zuerst fragen, wie viel man verlieren kann. Erst danach, wie viel man gewinnt.
- Ausfälle gehören von Anfang an in den Plan.
- Eine Idee zu verwerfen, ist auch ein Ergebnis.

## Selber anschauen

| Ordner | Inhalt |
|---|---|
| [`paper_trader/`](paper_trader) | Der erste Bot, dazu die Tests zu Hebel, Nachkaufen und Verdoppeln |
| [`pi_bot/`](pi_bot) | Der zweite Bot mit Monte-Carlo-Test, Ausfallschutz und 114 Tests |
| [`docs/analyse.md`](docs/analyse.md) | Alle Zahlen und Rechenwege zum ersten Bot |

Den ersten Bot startet `docker compose up -d --build`, das Dashboard läuft dann auf Port 8088. Die Kurse kommen von öffentlichen Schnittstellen, ein Konto braucht es nicht.

Code und Analyse sind zusammen mit Claude entstanden. Das hier ist ein Lernprojekt und keine Anlageberatung.
