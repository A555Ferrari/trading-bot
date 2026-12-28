# Trading-Bot, abgeschaltet

**Deutsch** | [English](README.en.md)

Ich wollte einen Bot, der für mich mit Krypto handelt. Von September bis Dezember 2026 habe ich gebaut, getestet und verworfen. Gefunden habe ich keine Strategie, die sich lohnt.

Es war immer nur Spielgeld.

## So lief der erste Bot

![Kontoverlauf: von 11 auf 14 Dollar und wieder zurück](bilder/verlauf.svg)

Nach gut zwei Wochen war er rund 25 % im Plus. Danach ging fast alles wieder verloren. Mit Gebühren blieben etwa 5 %.

Also wollte ich wissen: War das Können oder Glück?

## Kurzer Test, langer Test

![Grösster Rückgang: 12,6 % in 208 Tagen, 55,8 % in 416 Tagen](bilder/einbruch.svg)

Gleicher Bot, gleiche Regeln. In 208 Tagen mit steigenden Kursen machte er fast 97 % Gewinn. Über 416 Tage waren es noch knapp 8 %, und zwischendurch war mehr als die Hälfte weg.

Der Grund: Er hielt bis zu 16 Währungen gleichzeitig. Das sah nach viel Abwechslung aus, war aber eine einzige grosse Wette auf Krypto.

## Der Monte-Carlo-Test

![5000 Durchläufe mit denselben Trades in anderer Reihenfolge](bilder/montecarlo.svg)

Man nimmt alle Trades aus einem Test und mischt die Reihenfolge, 5000-mal. Das Ende ist immer gleich, der Weg dahin nicht. In echt ging es höchstens 13 % runter, mit Pech wären es 39 % gewesen.

Das Bild verrät noch etwas: die senkrechten Sprünge. Das ist jedes Mal derselbe Trade. **Ein einziger von 276 brachte mehr als die Hälfte des Gewinns.** Ohne diesen Glückstreffer sieht die Strategie viel gewöhnlicher aus.

## Was ich alles probiert habe

| Idee | Was herauskam |
|---|---|
| **Schnell handeln** (Stundenkurse, zweifacher Hebel) | Von 2018 bis 2022 sehr gut. In den Jahren ab 2023, die der Test vorher nie gesehen hatte, im Mittel **15 % Verlust pro Jahr**. |
| **Nach Verlust verdoppeln** | Nach rund 200 Trades in **50 % der Fälle Schulden** |
| **Hebel** | Mehr Gewinn, aber genauso viel mehr Risiko |
| **Bei Gewinn nachkaufen** | Half ein wenig |
| **Langsam dem Trend folgen** (Bitcoin und Ether) | Rund 14 % pro Jahr im Test. Bei 250 Franken sind das **3 Franken im Monat**, vor dem Strom. |

## Was, wenn der Strom ausfällt?

![Nach einem Stromausfall geht der Bot die verpassten Kerzen der Reihe nach durch](bilder/stromausfall.svg)

Der erste Bot lief anfangs auf dem MacBook. Deckel zu, Bot weg. Mit echtem Geld kann das teuer werden: Der Kurs fällt, und niemand verkauft. Beim zweiten Bot auf dem Raspberry Pi war das von Anfang an eingeplant.

| Was passiert | Was der Bot macht |
|---|---|
| **Strom weg** | Alles ist sofort fest gespeichert. Er startet von selbst wieder und holt nötige Verkäufe nach. Verpasste Käufe nicht, die gelten nicht mehr. |
| **Internet weg** | Er läuft weiter und handelt erst wieder mit frischen Kursen |
| **Er verliert zu viel** | Notbremse: Er verkauft alles und bleibt aus, bis ich ihn freigebe |

Am 23. November war nachts zehn Minuten kein Internet da. Alle vier Bots liefen danach normal weiter.

## Und dann?

Auf dem Raspberry Pi liefen vier Varianten eine Woche lang. Zusammen machten sie **keinen einzigen Trade**. Kein Fehler, es kam einfach kein Signal. Da war für mich Schluss.

<details>
<summary><b>Wie ich genau getestet habe</b></summary>

1. **Mit alten Kursen durchspielen**, als wäre es live. Der zweite Bot rechnet Gebühren und schlechtere Preise mit ein.
2. **Lernen und Prüfen trennen.** Ausgewählt mit den Jahren 2018 bis 2022, geprüft mit den Jahren ab 2023.
3. **Gegen den Zufall antreten.** Ist die Strategie besser, als zufällig zu kaufen? Eine frühere Lieblingsstrategie schaffte das nicht zuverlässig.
4. **Monte-Carlo-Test** mit 5000 Durchläufen.
5. **Absichtlich schlechter machen:** doppelte Gebühren, schlechtere Preise, andere Einstellungen.

Bitcoin und Ether sind im Nachhinein die Gewinner. Mit 14 Währungen einzeln getestet, brachte die langsame Strategie im Mittel nur 3,5 % pro Jahr. Bitcoin einfach zu behalten brachte von 2017 bis 2026 etwa 16 % pro Jahr, mit Einbrüchen von über 75 %.

Alle Zahlen zum ersten Bot stehen in der [Analyse](docs/analyse.md).

</details>

<details>
<summary><b>Code anschauen und starten</b></summary>

| Ordner | Inhalt |
|---|---|
| [`paper_trader/`](paper_trader) | Der erste Bot, dazu die Tests zu Hebel, Nachkaufen und Verdoppeln |
| [`pi_bot/`](pi_bot) | Der zweite Bot mit Monte-Carlo-Test, Ausfallschutz und 114 automatischen Tests |

Den ersten Bot startet `docker compose up -d --build`, das Dashboard läuft dann auf Port 8088. Ein Konto braucht es nicht.

</details>

Code und Analyse sind zusammen mit Claude entstanden. Das hier ist ein Lernprojekt und keine Anlageberatung.
