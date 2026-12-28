# The second bot (Raspberry Pi)

[Deutsch](README.md) | **English**

Only trades with play money. It ran in four versions on a Raspberry Pi 1 from 20 to 27 November 2026. Why it is switched off is explained on the [main page](../README.en.md).

| File | Content |
|---|---|
| `bot/main.py` | Main loop: fetch prices, catch up on missed candles, trade |
| `bot/strategy.py` | Buy and sell signals |
| `bot/risk.py` | Size per buy, daily limit, emergency brake |
| `bot/backtest.py` | Test with old prices, including fees |
| `bot/montecarlo.py` | Shuffle the order of the trades 5000 times |
| `bot/research_*.py` | Search for better strategies |
| `variants/` | Settings of the versions |
| `tests/` | 114 tests, also for internet and power cuts |

Try it:

```
python3 -m unittest discover -s tests
python3 -m bot.backtest --markets spot --strategies sma_trend --interval 240 --years 5.5 --fixed
```

The code also contains a part for real orders on the exchange. It was **never tested on the exchange** and never used.
