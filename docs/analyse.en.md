# Analysis: leverage, pyramiding, martingale/doubling

[Deutsch](analyse.md) | **English**

**Date:** 2026-09-17
**Basis:** The live strategy at the time (MA20/50 crossover + RSI filter, 30% fixed fractional risk, SL 10%/TP 25%, universe of 16 assets, 30-minute candles), backtest over 10,000 candles (~208 days) per asset, real Binance data.

Pure analysis, none of this was switched on live. The Docker bot on the home server kept running unchanged with the previous, tested configuration (no leverage, no pyramiding, no martingale).

---

## Method

**Separate simulations** were built for all three techniques (not the live `Portfolio` class), because leverage, pyramiding and martingale need fundamentally different position mechanics. But they all use exactly the same buy and sell signals as the live bot (`strategy.generate_signal`), so only the position sizing varies, not the trading decision itself.

- **Baseline:** reference run with the current live logic (unchanged), as the yardstick for everything else.
- **Leverage:** 2x/3x/5x, liquidation simplified as `entry × (1 − 1/leverage)`. That is the **most favourable realistic assumption** (no maintenance margin buffer, no funding costs, no spread, no obligation to cover losses beyond 100% of the margin). Real exchanges are worse for the trader than this model.
- **Pyramiding:** buying more ONLY on a position that is already **winning** (not on a loss!), at most one extra tranche, only if the RSI isn't overbought yet. Deliberately not the same pattern as doubling after a loss.
- **Martingale:** fixed base unit (3.30 USD = 30% of 11 USD starting capital), doubles after every loss, resets after a win. Two versions tested: **capped** (can't spend more than is there, which the live bot would enforce technically anyway) and **uncapped** (with credit/debt, as a "real" martingale system would need in order to go through with the doubling).
- **Monte Carlo:** 5,000 simulated trade sequences, drawn from the **real, measured** distribution of trade results (1,256 closed trades, pooled over all 16 assets) or its key figures (win rate 37.2%, avg. win +3.44%, avg. loss −1.31%). Not an assumed model but a bootstrap from our own backtest.

**Limits that apply to all results:**
- ~208 days of history is a **small sample**, and the past in this window was mostly a rising market. Other market phases (long sideways or bear phases) would give different numbers.
- No real trading fees or slippage in these simulations (unlike the live dashboard, which shows fees separately).
- For leverage: no funding costs (charged continuously on perpetual futures), no spread. Both would make the leverage results worse in reality than shown here.

---

## 1) Leverage (2x / 3x / 5x)

| Leverage | Avg. return (16 assets) | Avg. max drawdown | Liquidations | Emergency stop triggered |
|---|---|---|---|---|
| 1x (baseline) | +10.9% | 6.0% | 0 | 0/16 |
| 2x | +22.1% | 11.6% | 0 | 0/16 |
| 3x | +33.4% | 16.9% | 0 | 0/16 |
| 5x | +55.6% | 26.5% | 0 | 0/16 |

*(Avg. = simple average over all 16 assets, no weighting)*

**Key finding: return AND drawdown scale almost linearly with leverage.** Not much of a surprise, since the same signals and stops are used and only the position size changes. At 5x the average max drawdown would have been **26.5%** (Solana even 35.4%). With only 10 CHF of capital that seems trivial, but the ratio of chance of profit to depth of loss clearly gets worse.

**Surprising: 0 liquidations across all 16 assets and all leverage levels.** The reason: at 2x to 5x leverage our fixed stop-loss (−10% price move) is **always closer to the entry** than the calculated liquidation threshold (−50% at 2x, −33% at 3x, −20% at 5x), so our own stop-loss always kicks in first. That is a side effect of the risk discipline already in place, not a merit of leverage itself. **With a looser stop-loss (e.g. 25%, like our take-profit) or leverage above 10x this would reverse**, and real liquidations would be the rule, not the exception.

### ⚠️ The real catch with leverage: unattended periods

This is not a hypothetical risk, it has already **really happened** in this project: the bot ran on the Mac for a while and stood still several times for longer periods because of clamshell sleep cycles, and a full reboot once killed the process completely (~1.5 hours of downtime until it was restarted by hand). Even running in Docker on the home server has **no guaranteed 100% availability** (power cut, network outage, Docker crash, server reboot without an autostart check).

The simulation model above assumes that every candle is checked, exactly as in the backtest. **In reality, with outages, that is wrong:**

- **Without leverage:** an outage means at most that the stop-loss kicks in somewhat late and at a worse price (see the AVAX/LINK experience in mid-September: annoying, but limited to the amount invested).
- **With leverage:** during an outage **nobody watches our stop-loss any more**, but the exchange keeps running its **own liquidation engine regardless**, whether or not our bot is running. A price crash during several hours of downtime (e.g. at night, as observed several times) would lead to liquidation by the exchange, at a price our model doesn't capture at all. Potentially much worse, and depending on the exchange without protection against a negative balance (then real debt, not just total loss of the margin).

**This is the decisive reason why leverage is fundamentally riskier for a bot that is unattended at times than the pure return and drawdown numbers above show.** This risk isn't in the table above at all, because the backtest model assumes "always awake".

---

## 2) Pyramiding (buying more when winning)

| Activation | Avg. return | Diff. to baseline | Improved | Worsened |
|---|---|---|---|---|
| Baseline (no pyramiding) | +10.9% | - | - | - |
| from +8% in profit | +13.3% | **+2.4pp** | 10 of 16 assets | 4 of 16 (BNB, NEAR, Aave, Injective) |
| from +15% in profit | +13.0% | **+2.1pp** | 7 of 16 assets | 4 of 16 |

**Honest finding: slightly positive, but weak and not everywhere.** Unlike the trailing stop test (which clearly did NOT help), pyramiding shows a **broader, more consistent slight improvement** across most assets, not a lucky hit from a single outlier as with the trailing stop. Stellar (+8.6pp and +10.3pp) and Cardano (+6.3pp and +5.9pp) benefit most. Aave and Near get slightly worse (−3.4pp / −3.5pp).

**Important for context:** conceptually this is something **fundamentally different** from martingale/doubling. Here we only add to a position that is already **winning**, not to a losing one. The position size stays tied to the current capital (fixed fractional), there is no escalation pattern. The drawdown only rises moderately (on average 1 to 2 percentage points above the baseline), because the second tranche is only bought after a price rise that has already been confirmed.

---

## 3) Martingale / doubling after a loss

### Historical run (capped: can't spend more than is there)

All 16 assets throughout: **"HIT THE CASH LIMIT"**. With only 11 USD starting capital and a base unit of 3.30 USD, **a single losing streak of 2 trades** is enough to push the doubling (3.30 → 6.60 → 13.20 USD) beyond the entire available capital. At this capital size the capped martingale is **in effect no longer a real martingale**, it quickly degenerates into "putting almost everything on the next 1 or 2 trades". The historical returns look good (avg. +27.5%, from −2.7% for Solana to +79.8% for Filecoin), but **that is exactly what is deceptive about martingale**: in a window with a mostly positive direction (208 days, mostly a rising market) it looks like success, because losing streaks were rarely long enough to really escalate.

### Monte Carlo: capped vs. uncapped

The capped Monte Carlo simulation (position size can't exceed cash) shows a **0% probability of ruin** for martingale on both time horizons. **That is misleading when read in isolation.** It is an artefact of the cap, not proof of safety: as soon as the capital is too small to keep doubling, the "doubling strategy" is stopped automatically before the actual dynamics of ruin can even begin.

**Hence the decisive second simulation: uncapped (with credit/debt), as a real martingale system would need in order to follow through with the doubling logic.** Exactly the scenario warned about at the start of this project:

| Time horizon | Probability of going into debt | Avg. depth of debt (when it happens) | Worst simulated case | Median final return |
|---|---|---|---|---|
| Short (~15 trades, 2-4 weeks) | **5.3%** | −88 USD (≈8x starting capital) | −1,405 USD (≈127x starting capital) | +17.5% |
| Long (~200 trades, 6-12 months) | **50.3%** | −7,893 USD (≈718x starting capital) | **−11,601,025 USD** | +1,061% |

**This is the concrete, number-based confirmation of the original rejection right at the start of this project.** The pattern is classic for martingale: the **median** outcome looks fantastic (the strategy does have a real statistical edge, a 37% win rate with an avg. win of 3.44% vs. an avg. loss of only 1.31%, profitable on average), because most simulated paths never catch a catastrophic losing streak. But the probability of such a streak **rises with the number of trades** (50/50 after 200 trades!), and **when it happens, the damage isn't linear but explosive** (a loss of millions from 10 CHF of starting capital). "Picking up pennies in front of a steamroller".

### ⚠️ Additional risk during downtime (the same problem as with leverage)

A position inflated by doubling that stays open unattended during one of the outages already experienced (Mac standby, server reboot) amplifies the existing "stop-loss reacts late" problem **in proportion to the position size**. With a position 8 to 10 times as large (as would arise after 2 to 3 losses in a row), a late, worse exit price means correspondingly greater absolute damage, exactly at the moment when a losing streak is already under way.

---

## Recommendation

| Technique | Adopt in the live system? | Reasoning |
|---|---|---|
| **Leverage** | **No** | Return and drawdown scale linearly, there is no "free" advantage. The real risk (downtime during a liquidation window) can't be represented in the backtest at all, and an outage has already really happened once (reboot incident). Fundamentally unsuitable for a bot that is unattended at times. |
| **Pyramiding** | **Maybe, but not yet** | The only one of the three concepts with a real, broad (if weak) positive effect and no risk of escalation. A candidate for a later, clean round of testing, but we are still in the middle of the running 2-4 week test phase of the current configuration, and another change now would blur that series of measurements again. Only consider it after the current test phase, and then again with a clean test phase of its own, not directly live. |
| **Martingale/doubling** | **Under no circumstances** | The Monte Carlo numbers confirm exactly the mathematical ruin argument from the start of this project: a 50% probability of debt over 6-12 months, with potentially explosive losses far beyond the starting capital. The good median outcome makes it *more dangerous*, not safer, because it hides the tail risk. It stays rejected for the same reason as in the very first conversation of this project. |

**In short:** of the three ideas originally proposed, only **pyramiding** (buying more when winning, not when losing) stands up to an honest check, and even that only as a "consideration for later", not as an immediate change. Leverage and martingale both stay clearly rejected, now with concrete numbers instead of only the original argument on principle.

---

## Addendum (2026-09-17): deeper pyramiding analysis

The first pyramiding test above (only two thresholds, one time window) was deliberately kept brief. Here is a more thorough check on request: a broader sweep of thresholds, two tranche sizes, **two independent time windows** (robustness check against overfitting to a single historical window) and a breakdown per asset. Code: `paper_trader/pyramid_deep_analysis.py` (a pure analysis file, nothing live changed).

### Method

- **Window A:** 10,000 candles (~208 days, mostly a rising market), the same basis as all tests so far.
- **Window B:** 20,000 candles (~416 days), contains a real correction phase and was already the more critical comparison in the leverage analysis above.
- Sweep over 7 activation thresholds (+5% to +25% unrealised profit), each with a full and a half extra tranche.
- In addition: max. 1 vs. max. 2 extra tranches for the best configuration.
- All values taken live from `config.py` (universe of 16 assets, MA20/50, RSI filter, 30% base risk, SL 10%/TP 25%, 30-minute candles), not hardcoded twice.

### Result for window A (~208 days)

| Activation | Tranche | Sum | Avg. drawdown | Better/worse (of 16) |
|---|---|---|---|---|
| Baseline (no pyramiding) | - | 179.7% | 6.0% | - |
| +5% | full | 214.9% | 7.4% | 10 / 5 |
| +8% | full | 218.0% | 7.0% | 10 / 4 |
| **+10%** | **full** | **228.2%** | **6.8%** | **11 / 3** |
| +12% | full | 224.3% | 6.6% | 11 / 3 |
| +15% | full | 212.5% | 6.6% | 7 / 4 |
| +20% | full | 204.8% | 6.3% | 7 / 3 |
| +25% | full | 179.7% | 6.0% | 0 / 0 (never triggers) |
| +10% | half | 205.5% | 6.3% | 11 / 3 |
| +15% | half | 206.8% | 6.1% | 10 / 1 |

**Best result: +10% activation, full tranche.** Higher thresholds (20-25%) increasingly fizzle out, because many trades never get that far into profit before the crossover exit kicks in. That fits the already known sluggishness of this exit.

### Result for window B (~416 days, with a correction phase): the real robustness test

| Configuration | Sum | Avg. drawdown | Better/worse | Compared with window A |
|---|---|---|---|---|
| Baseline (no pyramiding) | 26.1% | 16.0% | - | 179.7% |
| +10%, full | **75.0%** | 16.8% | **13 / 1** | 228.2% |
| +12%, full | 71.3% | 16.5% | 11 / 3 | 224.3% |
| +15%, half | 58.0% | 16.1% | 11 / 2 | 206.8% |

**An important, positive finding: unlike in the trailing stop test, the result holds across both windows and is even relatively clearer on the longer, harder one.** The baseline itself collapses on the longer window (179.7% → 26.1%, because of the correction phase), but pyramiding with +10% clearly cushions the decline (228.2% → 75.0%) and improves **13 of 16 assets** (more than on the shorter window!), with only +0.8 percentage points more drawdown. That is **no overfitting artefact** as with the trailing stop. The effect is broad, consistent in both directions and not carried by a single outlier.

### Max. 1 vs. max. 2 extra tranches

| Tranches | Window A sum | Window A DD | Window B sum | Window B DD |
|---|---|---|---|---|
| **max. 1** | **228.2%** | 6.8% | **75.0%** | 16.8% |
| max. 2 | 217.4% | 6.9% | 65.8% | 16.8% |

**Two tranches are worse on both windows, not better.** On average the second addition buys too late in the trend and slightly dilutes the result without lowering the risk. That confirms the conservative limit intended from the start: **at most one extra tranche per position**, no further escalation.

### Detail per asset (final configuration: +10%, full tranche, max. 1, window A)

| Asset | Baseline | With pyramiding | Difference |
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
| Bitcoin | 8.7% | 8.7% | +0.0pp (never triggered) |
| Tron | 2.0% | 2.0% | +0.0pp (never triggered) |
| Near Protocol | 21.4% | 20.8% | −0.6pp |
| Binancecoin | 5.6% | 5.3% | −0.3pp |
| Aave | 5.3% | 4.1% | −1.2pp |

**11 improved, 3 slightly worse (all less than −1.5pp), 2 unchanged** (in this window Bitcoin and Tron never reached +10% unrealised profit before the exit, so pyramiding simply never kicked in, no negative effect). No asset carries the result alone, the improvement is spread widely.

### Verdict: pyramiding stands up to the deeper check

Unlike the trailing stop (which got worse on closer inspection), pyramiding is **not weakened but confirmed** by a deeper check, even more clearly on the longer, stricter time window. Recommended configuration: **activation at +10% unrealised profit, full tranche size (same position sizing rule as the base entry), at most 1 extra tranche per position.**

**Limits that still apply (unchanged):** both windows come from overlapping, mostly positive crypto market phases of the last ~14 months, and a bear phase lasting several years was not tested anywhere. No fees or slippage in this simulation. The robustness of "416 days confirms 208 days" is encouraging, but does not replace a real live test under new, unseen market conditions.

### Proposed code changes (NOT applied, only prepared for approval)

The following would be needed to activate pyramiding live. None of it was built into `config.py`, `portfolio.py`, `runner.py` or `dashboard.py`. It deliberately remains only a description until it is explicitly approved.

**1) `config.py`: new parameters:**
```python
# Pyramiding: buy more ONLY on a position that is already winning (not on
# a loss - no martingale pattern). Validated by backtest over two
# independent time windows (~208d and ~416d), see
# docs/analyse.en.md.
PYRAMID_ENABLED = False          # deliberately off until explicitly approved
PYRAMID_ACTIVATION_PCT = 0.10    # from +10% unrealised profit
PYRAMID_MAX_TRANCHES = 1         # max. 1 extra tranche - more was worse in the test
```

**2) `portfolio.py`: extend the `Position` dataclass by one field** (same pattern as `highest_price` for the rejected trailing stop):
```python
@dataclass
class Position:
    asset: str
    quantity: float
    entry_price: float
    stop_loss: float
    take_profit: float
    highest_price: float = 0.0
    tranches_added: int = 0   # NEW
```
And when loading from JSON (`_load_or_init`), safeguard it with `.setdefault("tranches_added", 0)` as for `highest_price`, so that existing saved positions without the field don't crash.

**3) `portfolio.py`: new method**, analogous to `check_exits`:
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

**4) `runner.py`: where it is called**, in `run_once()`, after the existing `check_exits` call and before the signal is evaluated, only if the asset already holds a position:
```python
if config.PYRAMID_ENABLED and asset in portfolio.state.positions:
    trade = portfolio.try_pyramid(
        asset, current_price, rsi_val,
        config.PYRAMID_ACTIVATION_PCT, config.PYRAMID_MAX_TRANCHES,
        config.RSI_OVERBOUGHT, config.STOP_LOSS_PCT, config.TAKE_PROFIT_PCT,
    )
    if trade:
        print(f"PYRAMID {trade.asset}: +{trade.quantity:.6f} @ {trade.price:.2f}, "
              f"new avg. entry, cash afterwards: {trade.cash_after:.2f} USD")
```
(`rsi_val` is already calculated in `run_once()` for the market overview, see the `_format_price`/overview block. Just reuse it, don't calculate it again.)

**5) Dashboard:** `dashboard.py` already shows trades generically by `reason`, so "PYRAMID" would simply appear as a new reason in the table, no template change needed. The positions table could optionally get a "tranches" column, but that isn't required.

**Recommendation for approval:** activate it only after the running 2-4 week test phase of the current configuration, then as a separate test round, also limited in time (don't change both at once), so that it stays clear which change had which effect.

---
---

## Addendum (2026-09-25): position limit against correlation risk

**Reason:** on 24 September the live bot opened 9 positions almost at once (10:01 to 19:19), because many crypto assets are strongly correlated and their MA crossover signal fired at nearly the same time. Question: does a hard limit on simultaneously open positions help against this cluster risk?

### How the method differs from all earlier tests

All earlier backtests (base backtest, leverage/martingale analysis, deeper pyramiding analysis) simulated **each of the 16 assets separately with its own full starting capital**. That doesn't show that live, all 16 assets **share one common cash account** and compete for capital. This test (`portfolio_backtest.py`) is the first to simulate **one single portfolio across all 16 assets at the same time**, candle by candle in lockstep, exactly as `runner.run_once()` does live.

### Result

| Window | Cap | Return | Max drawdown | Trades | Max. at once | Skipped |
|---|---|---|---|---|---|---|
| 208 days | unlimited | **+96.8%** | 12.6% | 2602 | 16 | 0 |
| 208 days | 3 | +66.7% | 13.7% | 914 | 3 | 829 |
| 208 days | 4 | +73.8% | 13.5% | 1194 | 4 | 692 |
| 208 days | 5 | +78.1% | 13.6% | 1438 | 5 | 573 |
| 208 days | 6 | +88.1% | 12.6% | 1660 | 6 | 466 |
| 416 days | unlimited | +7.7% | **55.8%** | 5356 | 16 | 0 |
| 416 days | 3 | +0.4% | 45.2% | 1849 | 3 | 1716 |
| 416 days | 4 | -0.4% | 50.1% | 2388 | 4 | 1453 |
| 416 days | 5 | +1.6% | 51.3% | 2868 | 5 | 1218 |
| 416 days | 6 | +5.8% | 52.9% | 3324 | 6 | 998 |

### Two important, opposing findings

**1) The correlation risk is real and worse than thought.** In the hard 416-day window (with a real correction phase) the **real portfolio drawdown is 55.8%**, far above anything the earlier single-asset backtests ever showed (typically 6-18% there). That confirms the original worry about the incident on 24 September: 16 "independent" positions are in truth one big, correlated bet on the crypto market as a whole.

**2) But the limit is NOT a clean solution for it.** In the calmer 208-day window a limit makes things **worse on both axes**: less return AND a slightly higher drawdown than without a limit. The reason: with fewer slots at once, each single position (under the same 30% cash rule) becomes relatively **larger**, not smaller. You swap "many small correlated bets" for "few large correlated bets", which doesn't really solve the concentration problem. Only in the hard window does the limit help at all (drawdown falls from 55.8% to 45-53%), but only moderately there too, and the return almost completely disappears (+7.7% → -0.4% to +1.6%).

### Verdict

**No clear recommendation for a simple position limit.** Unlike the trailing stop (clearly no) or pyramiding (clearly yes), the result here is mixed: the fix usually costs more than it brings, and even in the best case a very high drawdown (45%+) remains. A limit alone doesn't turn a correlated crypto portfolio into a diversified one. The actual problem (16 assets from one single, strongly correlated asset class) can't really be solved with this kind of fix.

**What this means in practice:**
- **For the running play money test:** no change. The unlimited version remains the one with the highest return in both windows, and without real money a 55.8% drawdown is annoying but not dangerous.
- **For a later decision about real money:** this 55.8% figure should weigh **prominently**. It shows that the balance of chance and risk with real money could look much worse than the single-asset backtests have suggested so far. A real solution would rather lie in smaller positions as the number of open positions grows (instead of a fixed 30% of the remaining capital), or in diversifying beyond correlated asset classes, not in a simple cap on the count. Neither was checked in this test, both are possible next steps.
