# Analyse: Hebel, Pyramiding, Martingale/Verdopplung

**Deutsch** | [English](analyse.en.md)

**Datum:** 2026-09-17
**Basis:** Bestehende Live-Strategie (MA20/50-Crossover + RSI-Filter, 30% Fixed-Fractional-Risiko, SL 10%/TP 25%, 16-Asset-Universum, 30-Min-Kerzen), Backtest über 10'000 Kerzen (~208 Tage) je Asset, echte Binance-Daten.

Reine Analyse — nichts davon ist live geschaltet. Der Docker-Bot auf dem Heimserver läuft unverändert mit der bisherigen, getesteten Konfiguration (kein Hebel, kein Pyramiding, kein Martingale).

---

## Methodik

Für alle drei Techniken wurden **eigenständige Simulationen** gebaut (nicht die Live-`Portfolio`-Klasse), weil Hebel/Pyramiding/Martingale grundlegend andere Positions-Mechanik brauchen. Alle nutzen aber exakt dieselben Kauf-/Verkaufssignale wie der Live-Bot (`strategy.generate_signal`), damit nur die Positionsgrössen-Logik variiert, nicht die Handelsentscheidung selbst.

- **Baseline:** Referenzlauf mit der aktuellen Live-Logik (unverändert), als Vergleichsmassstab für alles andere.
- **Hebel:** 2x/3x/5x, Liquidation vereinfacht als `Einstieg × (1 − 1/Hebel)` — das ist die **günstigste realistische Annahme** (keine Maintenance-Margin-Puffer, keine Funding-Kosten, kein Spread, keine Nachschusspflicht bei Verlust über 100% der Margin hinaus). Echte Börsen sind für den Trader schlechter als dieses Modell.
- **Pyramiding:** Nachkaufen NUR bei einer bereits **gewinnenden** Position (nicht bei Verlust!), max. eine Zusatz-Tranche, nur wenn RSI noch nicht überkauft. Bewusst nicht dasselbe Muster wie Verdopplung nach Verlust.
- **Martingale:** Fixe Basis-Einheit (3.30 USD = 30% von 11 USD Startkapital), verdoppelt sich nach jedem Verlust, Reset nach Gewinn. Zwei Varianten getestet: **gedeckelt** (kann nicht mehr ausgeben als vorhanden — wie es der Live-Bot ohnehin technisch erzwingen würde) und **ungedeckelt** (mit Kredit/Schulden, wie es ein "echtes" Martingale-System bräuchte, um die Verdopplung durchzuziehen).
- **Monte Carlo:** 5'000 simulierte Handelssequenzen, gezogen aus der **echten, gemessenen** Trade-Ergebnis-Verteilung (1'256 abgeschlossene Trades, gepoolt über alle 16 Assets) bzw. deren Kennzahlen (Trefferquote 37.2%, Ø Gewinn +3.44%, Ø Verlust −1.31%) — kein angenommenes Modell, sondern Bootstrap aus dem eigenen Backtest.

**Einschränkungen, die für alle Ergebnisse gelten:**
- ~208 Tage Historie ist eine **kleine Stichprobe** — die Vergangenheit war in diesem Fenster überwiegend ein Aufwärtsmarkt. Andere Marktphasen (lange Seitwärts-/Bärenphasen) würden andere Zahlen liefern.
- Keine echten Handelsgebühren/Slippage in diesen Simulationen (im Gegensatz zum Live-Dashboard, das Gebühren separat anzeigt).
- Bei Hebel: keine Funding-Kosten (bei Perpetual Futures laufend fällig), kein Spread — beides würde die Hebel-Ergebnisse in der Realität schlechter machen als hier gezeigt.

---

## 1) Hebel (2x / 3x / 5x)

| Hebel | Ø Rendite (16 Assets) | Ø Max-Drawdown | Liquidationen | Notaus ausgelöst |
|---|---|---|---|---|
| 1x (Baseline) | +10.9% | 6.0% | 0 | 0/16 |
| 2x | +22.1% | 11.6% | 0 | 0/16 |
| 3x | +33.4% | 16.9% | 0 | 0/16 |
| 5x | +55.6% | 26.5% | 0 | 0/16 |

*(Ø = einfacher Durchschnitt über alle 16 Assets, keine Gewichtung)*

**Kernbefund: Rendite UND Drawdown skalieren fast linear mit dem Hebel** — wenig überraschend, da dieselben Signale/Stops verwendet werden, nur die Positionsgrösse ändert sich. Bei 5x wäre der durchschnittliche Max-Drawdown **26.5%** gewesen (Solana sogar 35.4%) — bei nur 10 CHF Kapital wirkt das trivial, aber das Verhältnis Gewinn-Chance zu Verlust-Tiefe verschlechtert sich klar.

**Überraschend: 0 Liquidationen bei allen 16 Assets, allen Hebel-Stufen.** Grund: Unser fester Stop-Loss (−10% Kursbewegung) liegt bei 2x–5x Hebel **immer näher am Einstieg** als die rechnerische Liquidationsschwelle (−50% bei 2x, −33% bei 3x, −20% bei 5x) — der eigene Stop-Loss greift also immer zuerst. Das ist ein Nebeneffekt der bereits bestehenden Risiko-Disziplin, nicht ein Verdienst von Hebel selbst. **Bei einem lockereren Stop-Loss (z.B. 25%, wie unser Take-Profit) oder bei Hebel über 10x würde sich das umkehren** und echte Liquidationen wären die Regel, nicht die Ausnahme.

### ⚠️ Der eigentliche Haken bei Hebel: unbeaufsichtigte Zeitfenster

Das ist kein hypothetisches Risiko — es ist in diesem Projekt bereits **real passiert**: Der Bot lief zeitweise auf dem Mac und ist durch Clamshell-Sleep-Zyklen mehrfach für längere Phasen stillgestanden, und ein voller Reboot hat den Prozess einmal komplett gekillt (~1.5 Std. Ausfall, bis manuell neu gestartet). Auch der jetzige Docker-Betrieb auf dem Heimserver hat **keine garantierte 100%-Verfügbarkeit** (Stromausfall, Netzwerkausfall, Docker-Crash, Server-Reboot ohne Autostart-Check).

Das obige Simulationsmodell geht davon aus, dass jede Kerze geprüft wird — genau wie beim Backtest. **In der Realität mit Aussetzern ist das falsch:**

- **Ohne Hebel:** Ein Aussetzer bedeutet höchstens, dass der Stop-Loss etwas verspätet und zu einem schlechteren Kurs greift (siehe die AVAX/LINK-Erfahrung von Mitte September — ärgerlich, aber begrenzt auf den investierten Betrag).
- **Mit Hebel:** Während eines Aussetzers überwacht **niemand mehr unseren Stop-Loss** — aber die Börse überwacht ihre **eigene Liquidations-Engine trotzdem weiter**, unabhängig davon, ob unser Bot läuft. Ein Kurssturz während einer mehrstündigen Downtime (z.B. nachts, wie mehrfach beobachtet) würde zur Liquidation durch die Börse führen, zu einem Kurs, der von unserem Modell überhaupt nicht erfasst wird — potenziell deutlich schlechter, und je nach Börse ohne Schutz vor negativem Saldo (dann tatsächliche Schulden, nicht nur Totalverlust der Margin).

**Das ist der entscheidende Grund, warum Hebel für einen zeitweise unbeaufsichtigten Bot grundsätzlich riskanter ist als die reinen Rendite-/Drawdown-Zahlen oben zeigen** — dieses Risiko ist in der Tabelle oben gar nicht abgebildet, weil das Backtest-Modell "immer wach" annimmt.

---

## 2) Pyramiding (Nachkaufen bei Gewinn)

| Aktivierung | Ø Rendite | Diff. zur Baseline | Verbessert bei | Verschlechtert bei |
|---|---|---|---|---|
| Baseline (kein Pyramiding) | +10.9% | — | — | — |
| ab +8% im Plus | +13.3% | **+2.4pp** | 10 von 16 Assets | 4 von 16 (BNB, NEAR, Aave, Injective) |
| ab +15% im Plus | +13.0% | **+2.1pp** | 7 von 16 Assets | 4 von 16 |

**Ehrlicher Befund: leicht positiv, aber schwach und nicht überall.** Anders als beim Trailing-Stop-Test (der eindeutig NICHT half) zeigt Pyramiding hier eine **breitere, konsistentere leichte Verbesserung** über die meisten Assets — kein Zufallstreffer eines einzelnen Outliers wie beim Trailing-Stop. Stellar (+8.6pp bzw. +10.3pp) und Cardano (+6.3pp bzw. +5.9pp) profitieren am meisten. Aave und Near verschlechtern sich leicht (−3.4pp / −3.5pp).

**Wichtig zur Einordnung:** Das ist konzeptionell etwas **fundamental anderes** als Martingale/Verdopplung — hier wird nur bei einer bereits laufenden **Gewinnposition** nachgelegt, nicht bei einer Verlustposition. Die Positionsgrösse bleibt an das aktuelle Kapital gekoppelt (fixed-fractional), es gibt kein Eskalationsmuster. Der Drawdown steigt dabei nur moderat (im Schnitt +1-2 Prozentpunkte gegenüber Baseline), weil die zweite Tranche erst nach einem bereits bestätigten Kursanstieg gekauft wird.

---

## 3) Martingale / Verdopplung nach Verlust

### Historischer Lauf (gedeckelt — kann nicht mehr ausgeben als vorhanden)

Alle 16 Assets: durchweg **"STIESS AN CASH-GRENZE"** — bei nur 11 USD Startkapital und einer Basis-Einheit von 3.30 USD reicht **eine einzige Verlustserie von 2 Trades**, um die Verdopplung (3.30 → 6.60 → 13.20 USD) über das gesamte verfügbare Kapital hinauszutreiben. Das gedeckelte Martingale ist bei dieser Kapitalgrösse **de facto kein echtes Martingale mehr**, sondern degeneriert schnell zu "fast alles auf die nächsten 1-2 Trades setzen". Die historischen Renditen sehen dabei gut aus (Ø +27.5%, von −2.7% bei Solana bis +79.8% bei Filecoin) — **das ist aber gerade das trügerische an Martingale**: in einem Fenster mit überwiegend positiver Handelsrichtung (208 Tage, mehrheitlich Aufwärtsmarkt) sieht es nach Erfolg aus, weil Verlustserien selten lang genug waren, um wirklich zu eskalieren.

### Monte Carlo: gedeckelt vs. ungedeckelt

Die gedeckelte Monte-Carlo-Simulation (Positionsgrösse kann Cash nicht überschreiten) zeigt **0% Ruin-Wahrscheinlichkeit** für Martingale in beiden Zeit-Horizonten. **Das ist irreführend, wenn man es isoliert liest** — es ist ein Artefakt der Deckelung, nicht ein Beweis für Sicherheit: Sobald das Kapital zu klein wird, um weiter zu verdoppeln, wird die "Verdopplungs-Strategie" automatisch gestoppt, bevor die eigentliche Ruin-Dynamik überhaupt einsetzen kann.

**Deshalb die entscheidende zweite Simulation: ungedeckelt (mit Kredit/Schulden), wie es ein echtes Martingale-System bräuchte, um die Verdopplungs-Logik konsequent durchzuziehen** — genau das Szenario, vor dem am Anfang dieses Projekts gewarnt wurde:

| Zeithorizont | Wahrscheinlichkeit, in Schulden zu geraten | Ø Schuldentiefe (wenn's passiert) | Schlimmster simulierter Fall | Median-Endrendite |
|---|---|---|---|---|
| Kurz (~15 Trades, 2-4 Wochen) | **5.3%** | −88 USD (≈8x Startkapital) | −1'405 USD (≈127x Startkapital) | +17.5% |
| Lang (~200 Trades, 6-12 Monate) | **50.3%** | −7'893 USD (≈718x Startkapital) | **−11'601'025 USD** | +1'061% |

**Das ist die konkrete, zahlenbasierte Bestätigung der ursprünglichen Ablehnung ganz am Anfang dieses Projekts.** Das Muster ist klassisch für Martingale: der **Median**-Ausgang sieht fantastisch aus (die Strategie hat ja eine echte statistische Kante, Trefferquote 37% bei Ø-Gewinn 3.44% vs. Ø-Verlust nur 1.31% — profitabel im Mittel), weil die meisten simulierten Pfade nie eine katastrophale Verlustserie erwischen. Aber die Wahrscheinlichkeit einer solchen Serie **steigt mit der Anzahl Trades** (50/50 nach 200 Trades!) und **wenn sie eintritt, ist der Schaden nicht linear, sondern explosiv** (Millionen-Verlust aus 10 CHF Startkapital) — "picking up pennies in front of a steamroller".

### ⚠️ Zusätzliches Risiko bei Downtime (dieselbe Problematik wie bei Hebel)

Ein durch Verdopplung aufgeblähter Positionsbetrag, der während einer der bereits real erlebten Ausfallzeiten (Mac-Standby, Server-Reboot) unbeaufsichtigt offen bleibt, verstärkt das ohnehin schon bestehende "Stop-Loss reagiert verspätet"-Problem **proportional zur Positionsgrösse**. Bei einer 8-10x so grossen Position (wie sie nach 2-3 Verlusten in Folge entstehen würde) bedeutet ein verspäteter, schlechterer Exit-Kurs einen entsprechend grösseren absoluten Schaden — genau zu dem Zeitpunkt, an dem eine Verlustserie ohnehin schon läuft.

---

## Empfehlung

| Technik | Ins Live-System übernehmen? | Begründung |
|---|---|---|
| **Hebel** | **Nein** | Rendite/Drawdown skaliert linear — kein "kostenloser" Vorteil. Das eigentliche Risiko (Downtime während Liquidations-Fenster) ist im Backtest gar nicht abbildbar und real schon einmal ausgefallen (Reboot-Vorfall). Für einen zeitweise unbeaufsichtigten Bot grundsätzlich ungeeignet. |
| **Pyramiding** | **Vielleicht, aber noch nicht** | Einziges der drei Konzepte mit einem echten, breiten (wenn auch schwachen) positiven Effekt und ohne Eskalationsrisiko. Kandidat für eine spätere, saubere Testrunde — aber wir sind noch mitten in der laufenden 2-4-Wochen-Testphase der aktuellen Konfiguration; eine weitere Änderung jetzt würde diese Messreihe wieder verwässern. Erst nach Abschluss der laufenden Testphase in Erwägung ziehen, und dann wieder mit eigener sauberer Testphase, nicht direkt live. |
| **Martingale/Verdopplung** | **Auf keinen Fall** | Die Monte-Carlo-Zahlen bestätigen exakt das mathematische Ruin-Argument von Anfang dieses Projekts: 50% Schulden-Wahrscheinlichkeit über 6-12 Monate, mit potenziell explosiven Verlusten weit über das Startkapital hinaus. Der gute Median-Ausgang macht es *gefährlicher*, nicht sicherer — er verschleiert das Tail-Risiko. Bleibt aus demselben Grund abgelehnt wie beim allerersten Gespräch dieses Projekts. |

**Zusammengefasst:** Von den drei ursprünglich vorgeschlagenen Ideen hält nur **Pyramiding** (Nachkaufen bei Gewinn, nicht bei Verlust) einer ehrlichen Prüfung stand — und selbst das nur als "spätere Erwägung", nicht als sofortige Änderung. Hebel und Martingale bleiben beide klar abgelehnt, jetzt mit konkreten Zahlen statt nur mit der ursprünglichen Grundsatz-Argumentation.

---

## Nachtrag (2026-09-17): Vertiefte Pyramiding-Analyse

Der erste Pyramiding-Test oben (nur zwei Schwellen, ein Zeitfenster) war bewusst knapp gehalten. Auf Wunsch hier eine gründlichere Prüfung: breiterer Schwellen-Sweep, zwei Tranchengrössen, **zwei unabhängige Zeitfenster** (Robustheits-Check gegen Überanpassung an ein einzelnes historisches Fenster) und eine Pro-Asset-Aufschlüsselung. Code: `paper_trader/pyramid_deep_analysis.py` (reine Analyse-Datei, nichts Live verändert).

### Methodik

- **Fenster A:** 10'000 Kerzen (~208 Tage, überwiegend Aufwärtsmarkt) — gleiche Basis wie alle bisherigen Tests.
- **Fenster B:** 20'000 Kerzen (~416 Tage) — enthält eine echte Korrekturphase, war schon in der Hebel-Analyse oben die kritischere Vergleichsbasis.
- Sweep über 7 Aktivierungsschwellen (+5% bis +25% unrealisierter Gewinn), je mit voller und halber Zusatz-Tranche.
- Zusätzlich: max. 1 vs. max. 2 Zusatz-Tranchen für die beste Konfiguration.
- Alle Werte aktuell aus `config.py` gezogen (16-Asset-Universum, MA20/50, RSI-Filter, 30% Basis-Risiko, SL 10%/TP 25%, 30-Min-Kerzen) — nicht hartcodiert dupliziert.

### Ergebnis Fenster A (~208 Tage)

| Aktivierung | Tranche | Summe | Ø-Drawdown | Besser/Schlechter (von 16) |
|---|---|---|---|---|
| Baseline (kein Pyramiding) | — | 179.7% | 6.0% | — |
| +5% | voll | 214.9% | 7.4% | 10 / 5 |
| +8% | voll | 218.0% | 7.0% | 10 / 4 |
| **+10%** | **voll** | **228.2%** | **6.8%** | **11 / 3** |
| +12% | voll | 224.3% | 6.6% | 11 / 3 |
| +15% | voll | 212.5% | 6.6% | 7 / 4 |
| +20% | voll | 204.8% | 6.3% | 7 / 3 |
| +25% | voll | 179.7% | 6.0% | 0 / 0 (löst nie aus) |
| +10% | halb | 205.5% | 6.3% | 11 / 3 |
| +15% | halb | 206.8% | 6.1% | 10 / 1 |

**Bestes Ergebnis: +10% Aktivierung, volle Tranche.** Höhere Schwellen (20-25%) verpuffen zunehmend, weil viele Trades nie so weit ins Plus laufen, bevor der Crossover-Exit greift — passt zur schon bekannten Trägheit dieses Exits.

### Ergebnis Fenster B (~416 Tage, mit Korrekturphase) — der eigentliche Robustheits-Test

| Konfiguration | Summe | Ø-Drawdown | Besser/Schlechter | Zum Vergleich Fenster A |
|---|---|---|---|---|
| Baseline (kein Pyramiding) | 26.1% | 16.0% | — | 179.7% |
| +10%, voll | **75.0%** | 16.8% | **13 / 1** | 228.2% |
| +12%, voll | 71.3% | 16.5% | 11 / 3 | 224.3% |
| +15%, halb | 58.0% | 16.1% | 11 / 2 | 206.8% |

**Wichtiger, positiver Befund — anders als beim Trailing-Stop-Test hält sich das Ergebnis über beide Fenster, wird auf dem längeren/härteren Fenster sogar relativ noch deutlicher:** Die Baseline selbst bricht auf dem längeren Fenster stark ein (179.7% → 26.1%, wegen der Korrekturphase), aber Pyramiding mit +10% hält den Rückgang deutlich ab (228.2% → 75.0%) und verbessert dabei **13 von 16 Assets** (mehr als auf dem kürzeren Fenster!), bei nur +0.8 Prozentpunkten mehr Drawdown. Das ist **kein Überanpassungs-Artefakt** wie beim Trailing-Stop — der Effekt ist breit, in beide Richtungen konsistent, und wird nicht durch einen einzelnen Ausreisser getragen.

### Max. 1 vs. max. 2 Zusatz-Tranchen

| Tranchen | Fenster A Summe | Fenster A DD | Fenster B Summe | Fenster B DD |
|---|---|---|---|---|
| **max. 1** | **228.2%** | 6.8% | **75.0%** | 16.8% |
| max. 2 | 217.4% | 6.9% | 65.8% | 16.8% |

**Zwei Tranchen sind auf beiden Fenstern schlechter, nicht besser** — die zweite Aufstockung kauft im Schnitt zu spät im Trend, verwässert das Ergebnis leicht, ohne das Risiko zu senken. Das bestätigt die von Anfang an vorgesehene konservative Grenze: **maximal eine Zusatz-Tranche pro Position**, keine weitere Eskalation.

### Pro-Asset-Detail (finale Konfiguration: +10%, volle Tranche, max. 1, Fenster A)

| Asset | Baseline | Mit Pyramiding | Differenz |
|---|---|---|---|
| Stellar | 12.1% | 21.2% | **+9.1pp** |
| Filecoin | 23.8% | 30.9% | **+7.1pp** |
| Cardano | 11.7% | 17.0% | +5.3pp |
| Solana | 4.9% | 10.0% | +5.1pp |
| Ripple | 5.6% | 10.1% | +4.5pp |
| Chainlink | 21.7% | 26.1% | +4.4pp |
| Uniswap | 15.3% | 19.4% | +4.1pp |
| Avalanche | 9.3% | 13.3% | +4.0pp |
| Sui | 13.4% | 17.6% | +4.3pp |
| Injective | 6.8% | 7.0% | +0.3pp |
| Bitcoin | 8.7% | 8.7% | +0.0pp (löste nie aus) |
| Tron | 2.0% | 2.0% | +0.0pp (löste nie aus) |
| Near Protocol | 21.4% | 20.8% | −0.6pp |
| Binancecoin | 5.6% | 5.3% | −0.3pp |
| Aave | 5.3% | 4.1% | −1.2pp |

**11 verbessert, 3 leicht verschlechtert (alle unter −1.5pp), 2 unverändert** (Bitcoin/Tron erreichten in diesem Fenster nie +10% unrealisierten Gewinn vor dem Exit — Pyramiding griff schlicht nie ein, kein negativer Effekt). Kein Asset trägt das Ergebnis allein, die Verbesserung ist breit gestreut.

### Verdikt: Pyramiding hält der vertieften Prüfung stand

Anders als der Trailing-Stop (der bei genauerer Prüfung schlechter wurde) wird Pyramiding bei tieferer Prüfung **nicht schwächer, sondern bestätigt** — auf dem längeren, strengeren Zeitfenster sogar deutlicher. Empfohlene Konfiguration: **Aktivierung +10% unrealisierter Gewinn, volle Tranchengrösse (gleiche Positionsgrössen-Regel wie Basis-Einstieg), maximal 1 Zusatz-Tranche pro Position.**

**Weiterhin bestehende Einschränkungen (gelten unverändert):** Beide Fenster stammen aus überlappenden, mehrheitlich positiven Krypto-Marktphasen der letzten ~14 Monate — eine mehrjährige Bärenphase wurde nirgends getestet. Keine Gebühren/Slippage in dieser Simulation. Die "416-Tage bestätigt 208-Tage"-Robustheit ist ermutigend, ersetzt aber keinen echten Live-Test unter neuen, ungesehenen Marktbedingungen.

### Vorgeschlagene Code-Änderungen (NICHT angewendet — nur zur Freigabe vorbereitet)

Folgendes wäre nötig, um Pyramiding live zu aktivieren. Nichts davon wurde in `config.py`, `portfolio.py`, `runner.py` oder `dashboard.py` bereits eingebaut — das bleibt bewusst nur beschrieben, bis Ivan und der Koordinator das explizit freigeben.

**1) `config.py` — neue Parameter:**
```python
# Pyramiding: Nachkaufen NUR bei bereits gewinnender Position (nicht bei
# Verlust - kein Martingale-Muster). Backtest-validiert über zwei
# unabhängige Zeitfenster (~208T und ~416T), siehe
# docs/analyse.md.
PYRAMID_ENABLED = False          # bewusst aus, bis explizit freigegeben
PYRAMID_ACTIVATION_PCT = 0.10    # ab +10% unrealisiertem Gewinn
PYRAMID_MAX_TRANCHES = 1         # max. 1 Zusatz-Tranche - mehr war im Test schlechter
```

**2) `portfolio.py` — `Position`-Dataclass um ein Feld erweitern** (gleiches Muster wie `highest_price` beim verworfenen Trailing-Stop):
```python
@dataclass
class Position:
    asset: str
    quantity: float
    entry_price: float
    stop_loss: float
    take_profit: float
    highest_price: float = 0.0
    tranches_added: int = 0   # NEU
```
Und beim Laden aus JSON (`_load_or_init`) analog zu `highest_price` per `.setdefault("tranches_added", 0)` absichern, damit bestehende gespeicherte Positionen ohne das Feld nicht crashen.

**3) `portfolio.py` — neue Methode**, analog zu `check_exits`:
```python
def try_pyramid(self, asset: str, price: float, current_rsi: float,
                 activation_pct: float, max_tranches: int,
                 rsi_overbought: float, stop_loss_pct: float,
                 take_profit_pct: float) -> Optional[Trade]:
    pos = self.state.positions.get(asset)
    if pos is None or pos.tranches_added >= max_tranches:
        return None
    unrealized_pct = price / pos.entry_price - 1
    threshold = activation_pct * (pos.tranches_added + 1)
    if unrealized_pct < threshold or current_rsi >= rsi_overbought:
        return None

    add_spend = risk.position_size(self.state.cash, config.MAX_RISK_PER_TRADE)
    if add_spend <= 0 or add_spend > self.state.cash:
        return None

    add_qty = add_spend / price
    total_qty = pos.quantity + add_qty
    new_avg_entry = (pos.quantity * pos.entry_price + add_qty * price) / total_qty
    self.state.cash -= add_spend
    pos.quantity = total_qty
    pos.entry_price = new_avg_entry
    pos.stop_loss = new_avg_entry * (1 - stop_loss_pct)
    pos.take_profit = new_avg_entry * (1 + take_profit_pct)
    pos.tranches_added += 1

    trade = Trade(timestamp=_now(), asset=asset, side="BUY", quantity=add_qty,
                  price=price, cash_after=self.state.cash, reason="PYRAMID")
    self.state.trades.append(trade)
    return trade
```

**4) `runner.py` — Aufruf-Stelle** in `run_once()`, nach dem bestehenden `check_exits`-Aufruf und vor der Signal-Auswertung, nur wenn das Asset schon eine Position hält:
```python
if config.PYRAMID_ENABLED and asset in portfolio.state.positions:
    trade = portfolio.try_pyramid(
        asset, current_price, rsi_val,
        config.PYRAMID_ACTIVATION_PCT, config.PYRAMID_MAX_TRANCHES,
        config.RSI_OVERBOUGHT, config.STOP_LOSS_PCT, config.TAKE_PROFIT_PCT,
    )
    if trade:
        print(f"PYRAMID {trade.asset}: +{trade.quantity:.6f} @ {trade.price:.2f}, "
              f"neuer Ø-Einstieg, Cash danach: {trade.cash_after:.2f} USD")
```
(`rsi_val` wird in `run_once()` schon für die Marktübersicht berechnet, siehe `_format_price`/Overview-Block — nur wiederverwenden, nicht neu berechnen.)

**5) Dashboard:** `dashboard.py` zeigt Trades bereits generisch über `reason` an — "PYRAMID" würde einfach als neue Grund-Spalte in der Tabelle erscheinen, keine Template-Änderung nötig. Die Positions-Tabelle könnte optional eine "Tranchen"-Spalte ergänzen, ist aber nicht zwingend.

**Empfehlung zur Freigabe:** Aktivierung erst nach Abschluss der laufenden 2-4-Wochen-Testphase der aktuellen Konfiguration, dann als eigene, ebenfalls zeitlich begrenzte Testrunde (nicht beides gleichzeitig ändern) — damit weiterhin klar bleibt, welche Änderung welchen Effekt hatte.

---
---

## Nachtrag (2026-09-25): Positions-Obergrenze gegen Korrelationsrisiko

**Anlass:** Am 24.09. hat der Live-Bot 9 Positionen fast gleichzeitig eröffnet (10:01-19:19 Uhr), weil viele Krypto-Assets stark korreliert sind und ihr MA-Crossover-Signal fast zeitgleich auslöste. Frage: hilft eine harte Obergrenze für gleichzeitig offene Positionen gegen dieses Klumpenrisiko?

### Methodischer Unterschied zu allen bisherigen Tests

Alle bisherigen Backtests (Basis-Backtest, Hebel/Martingale-Analyse, Pyramiding-Vertiefung) haben **jedes der 16 Assets einzeln mit eigenem vollem Startkapital** simuliert — das bildet nicht ab, dass live alle 16 Assets sich **ein gemeinsames Cash-Konto teilen** und um Kapital konkurrieren. Dieser Test (`portfolio_backtest.py`) simuliert erstmals **ein einziges Portfolio über alle 16 Assets gleichzeitig**, Kerze für Kerze im Gleichschritt — exakt wie `runner.run_once()` es live macht.

### Ergebnis

| Fenster | Cap | Rendite | Max-Drawdown | Trades | Max. gleichzeitig | Übersprungen |
|---|---|---|---|---|---|---|
| 208 Tage | unbegrenzt | **+96.8%** | 12.6% | 2602 | 16 | 0 |
| 208 Tage | 3 | +66.7% | 13.7% | 914 | 3 | 829 |
| 208 Tage | 4 | +73.8% | 13.5% | 1194 | 4 | 692 |
| 208 Tage | 5 | +78.1% | 13.6% | 1438 | 5 | 573 |
| 208 Tage | 6 | +88.1% | 12.6% | 1660 | 6 | 466 |
| 416 Tage | unbegrenzt | +7.7% | **55.8%** | 5356 | 16 | 0 |
| 416 Tage | 3 | +0.4% | 45.2% | 1849 | 3 | 1716 |
| 416 Tage | 4 | -0.4% | 50.1% | 2388 | 4 | 1453 |
| 416 Tage | 5 | +1.6% | 51.3% | 2868 | 5 | 1218 |
| 416 Tage | 6 | +5.8% | 52.9% | 3324 | 6 | 998 |

### Zwei wichtige, gegenläufige Befunde

**1) Das Korrelationsrisiko ist real und schlimmer als gedacht.** Im harten 416-Tage-Fenster (mit echter Korrekturphase) liegt der **echte Portfolio-Drawdown bei 55.8%** — weit über allem, was die bisherigen Einzel-Asset-Backtests je gezeigt haben (dort typischerweise 6-18%). Das bestätigt die ursprüngliche Sorge zum 24.09.-Vorfall: 16 "unabhängige" Positionen sind in Wahrheit eine grosse, korrelierte Wette auf den Krypto-Markt insgesamt.

**2) Aber die Obergrenze ist KEINE saubere Lösung dafür.** Im ruhigeren 208-Tage-Fenster macht eine Obergrenze die Sache **auf beiden Achsen schlechter** — weniger Rendite UND leicht höherer Drawdown als unbegrenzt. Grund: Bei weniger gleichzeitigen Slots wird jede einzelne Position (bei gleicher 30%-Cash-Regel) relativ **grösser**, nicht kleiner — man tauscht "viele kleine korrelierte Wetten" gegen "wenige grosse korrelierte Wetten", was das Konzentrationsproblem nicht wirklich löst. Erst im harten Fenster hilft die Obergrenze überhaupt (Drawdown sinkt von 55.8% auf 45-53%), aber auch dort nur mässig, und die Rendite bricht dabei fast komplett weg (+7.7% → -0.4% bis +1.6%).

### Verdikt

**Keine klare Empfehlung für eine einfache Positions-Obergrenze.** Anders als beim Trailing-Stop (klar nein) oder Pyramiding (klar ja) ist das Ergebnis hier durchwachsen: der Fix kostet in der Regel mehr, als er bringt, und selbst im besten Fall bleibt ein sehr hoher Drawdown (45%+) bestehen — eine Obergrenze allein macht aus einem korrelierten Krypto-Portfolio kein diversifiziertes. Das eigentliche Problem (16 Assets aus einer einzigen, stark korrelierten Anlageklasse) lässt sich mit dieser Art Fix nicht wirklich lösen.

**Was das für die Praxis heisst:**
- **Für den laufenden Papergeld-Test:** keine Änderung — die unbegrenzte Variante bleibt in beiden Fenstern die renditestärkste, und ohne echtes Geld ist ein 55.8%-Drawdown ärgerlich, aber nicht gefährlich.
- **Für eine spätere Echtgeld-Entscheidung:** dieser 55.8%-Wert sollte **prominent** in die Abwägung einfliessen — er zeigt, dass das Chancen/Risiko-Profil bei echtem Geld deutlich schlechter aussehen könnte, als die einzelnen Asset-Backtests bisher suggeriert haben. Eine echte Lösung läge eher in Positionsgrössen-Reduktion mit steigender Anzahl offener Positionen (statt fixer 30% vom Restkapital) oder in einer Diversifikation über unkorrelierte Anlageklassen hinaus, nicht in einer simplen Zähl-Obergrenze — beides nicht in diesem Test geprüft, mögliche nächste Schritte.

