# Trading bot, switched off

[Deutsch](README.md) | **English**

I wanted a bot that trades crypto for me. From September to December 2026 I built, tested and scrapped. I didn't find a strategy that pays off.

It was only ever play money.

## How the first bot did

![Account value: from 11 to 14 dollars and back again](bilder/verlauf.en.svg)

After a good two weeks it was up about 25%. After that almost all of it was lost again. With fees, about 5% remained.

So I wanted to know: was that skill or luck?

## Short test, long test

![Biggest drop: 12.6% in 208 days, 55.8% in 416 days](bilder/einbruch.en.svg)

Same bot, same rules. In 208 days of rising prices it made almost 97% profit. Over 416 days it was barely 8%, and along the way more than half was gone.

The reason: it held up to 16 currencies at the same time. That looked like a lot of variety, but it was one single big bet on crypto.

## The Monte Carlo test

![5000 runs with the same trades in a different order](bilder/montecarlo.en.svg)

You take all trades from a test and shuffle their order, 5000 times. The end is always the same, the way there isn't. In reality it dropped 13% at most, with bad luck it would have been 39%.

The picture shows something else: the vertical jumps. That is the same trade every time. **A single one out of 276 brought in more than half of the profit.** Without that lucky hit the strategy looks much more ordinary.

## Everything I tried

| Idea | Result |
|---|---|
| **Trading fast** (hourly prices, double leverage) | Very good from 2018 to 2022. In the years from 2023 on, which the test had never seen before, **a loss of 15% per year** on average. |
| **Doubling after a loss** | After around 200 trades, **in debt in 50% of cases** |
| **Leverage** | More profit, but just as much more risk |
| **Buying more when winning** | Helped a little |
| **Slowly following the trend** (Bitcoin and Ether) | Around 14% per year in the test. With 250 francs that is **3 francs a month**, before electricity. |

## What if the power goes out?

![After a power cut the bot works through the missed candles in order](bilder/stromausfall.en.svg)

At first the first bot ran on my MacBook. Lid closed, bot gone. With real money that can get expensive: the price falls and nobody sells. The second bot, on the Raspberry Pi, was planned for that from the start.

| What happens | What the bot does |
|---|---|
| **Power out** | Everything is saved permanently right away. It starts again by itself and catches up on necessary sales. Not on missed buys, those no longer apply. |
| **Internet out** | It keeps running and only trades again once it has fresh prices |
| **It loses too much** | Emergency brake: it sells everything and stays off until I release it |

On 23 November there was no internet for ten minutes at night. All four bots carried on normally afterwards.

## And then?

Four versions ran on the Raspberry Pi for a week. Together they made **not a single trade**. No bug, there simply was no signal. That was the end for me.

<details>
<summary><b>How exactly I tested</b></summary>

1. **Play through old prices** as if it were live. The second bot includes fees and worse prices.
2. **Separate learning from checking.** Chosen with the years 2018 to 2022, checked with the years from 2023 on.
3. **Compete against chance.** Is the strategy better than buying at random? An earlier favourite didn't manage that reliably.
4. **Monte Carlo test** with 5000 runs.
5. **Make it worse on purpose:** double fees, worse prices, different settings.

In hindsight Bitcoin and Ether are the winners. Tested on 14 currencies one by one, the slow strategy only brought 3.5% per year on average. Simply holding Bitcoin brought about 16% per year from 2017 to 2026, with drops of more than 75%.

All numbers for the first bot are in the [analysis](docs/analyse.en.md).

</details>

<details>
<summary><b>Look at the code and run it</b></summary>

| Folder | Content |
|---|---|
| [`paper_trader/`](paper_trader) | The first bot, plus the tests on leverage, buying more and doubling |
| [`pi_bot/`](pi_bot/README.en.md) | The second bot with Monte Carlo test, outage protection and 114 automatic tests |

`docker compose up -d --build` starts the first bot, the dashboard then runs on port 8088. It doesn't need an account. Code comments and the dashboard are in German.

</details>

Code and analysis were made together with Claude. This is a learning project and not investment advice.
