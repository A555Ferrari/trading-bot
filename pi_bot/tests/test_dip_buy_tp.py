"""Strategie 4 (dip_buy mit Take-Profit +5 %, max. 72 Kerzen): Take-Profit, Gap, Zeit-Ausstieg, kein Stop, Strategie 3 unveraendert."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bot import strategy as S
from bot.db import DB
from bot.execution import PaperExecutor
from bot.main import Bot, load_config
from test_dip_buy import STEP, FakeFeed, flat, with_dip
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def params(tp):
    return S.DEFAULTS["dip_buy"].with_(tp_pct=tp, hold_bars=72)


class TestTakeProfitFunction(unittest.TestCase):
    def test_hit_when_high_reaches_level(self):
        c = [1000 * STEP, 100.0, 105.5, 99.0, 101.0]
        self.assertAlmostEqual(S.take_profit(params(5.0), 100.0, c, 1000 * STEP), 105.0)

    def test_not_hit_below_level(self):
        c = [1000 * STEP, 100.0, 104.9, 99.0, 101.0]
        self.assertIsNone(S.take_profit(params(5.0), 100.0, c, 1000 * STEP))

    def test_gap_above_level_fills_at_open(self):
        c = [1000 * STEP, 108.0, 110.0, 107.0, 109.0]
        self.assertEqual(S.take_profit(params(5.0), 100.0, c, 1000 * STEP), 108.0)

    def test_candle_before_entry_is_ignored(self):
        c = [999 * STEP, 100.0, 120.0, 99.0, 101.0]
        self.assertIsNone(S.take_profit(params(5.0), 100.0, c, 1000 * STEP))

    def test_off_without_tp_pct_so_strategy_3_is_unchanged(self):
        c = [1000 * STEP, 100.0, 150.0, 99.0, 101.0]
        self.assertIsNone(S.take_profit(S.DEFAULTS["dip_buy"], 100.0, c, 1000 * STEP))
        self.assertEqual(S.DEFAULTS["dip_buy"].tp_pct, 0.0)

    def test_other_strategies_never_use_it(self):
        c = [1000 * STEP, 100.0, 150.0, 99.0, 101.0]
        self.assertIsNone(S.take_profit(S.DEFAULTS["sma_trend"].with_(tp_pct=5.0), 100.0, c, 1000 * STEP))


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = load_config(os.path.join(ROOT, "variants", "s4.yaml"))
        self.cfg["paths"] = {"db": f"{self.tmp}/bot.db", "log": f"{self.tmp}/bot.log", "journal_csv": f"{self.tmp}/j.csv"}
        self.db = DB(self.cfg["paths"]["db"])
        self.feed = FakeFeed()
        for s in self.cfg["symbols"]:
            self.feed.data[s] = flat()
        self.feed.data["SOLUSDT"] = with_dip()
        co = self.cfg["costs"]
        self.ex = PaperExecutor(self.db, self.feed, self.cfg["capital_usdt"], co["taker_fee_spot"], co["slippage"])
        self.bot = Bot(self.cfg, self.db, self.feed, self.ex, notify_fn=lambda m: None)
        self.bot.tick()                                  # Dip-Kauf SOL bei ca. 94

    def candle(self, o, h, l, c, sym="SOLUSDT"):
        """Neue Kerze fuer alle Coins (SOL mit den gegebenen Werten, Rest flach), dann ein Bot-Schritt."""
        for s in self.cfg["symbols"]:
            ts = self.feed.data[s][-1][0] + STEP
            self.feed.data[s].append([ts, o, h, l, c, 1.0] if s == sym else [ts, 100.0, 100.1, 99.9, 100.0, 1.0])
        self.bot.tick()


class TestStrategy4(Case):
    def test_config_is_s4(self):
        self.assertEqual(self.cfg["strategy"], "dip_buy")
        self.assertEqual(self.cfg["params"]["dip_buy"]["hold_bars"], 72)
        self.assertEqual(self.cfg["params"]["dip_buy"]["tp_pct"], 5.0)
        self.assertEqual(self.cfg["paths"]["db"].endswith("bot.db"), True)
        raw = load_config(os.path.join(ROOT, "variants", "s4.yaml"))
        self.assertEqual(raw["paths"]["db"], "data/s4/bot.db")
        self.assertEqual(raw["risk"]["max_drawdown_pct"], 20.0)
        self.assertEqual(raw["capital_usdt"], 280)

    def test_opened_with_no_stop(self):
        p = self.db.positions()["SOLUSDT"]
        self.assertEqual(p["sl"], 0.0)

    def test_take_profit_closes_with_gain_and_reason_tp(self):
        entry = self.db.positions()["SOLUSDT"]["entry"]
        lvl = entry * 1.05
        self.candle(94.0, lvl + 0.5, 93.5, 95.0)          # Hoch ueber +5 %
        self.assertNotIn("SOLUSDT", self.db.positions())
        t = self.db.trades(1)[0]
        self.assertEqual(t["reason"], "TP")
        self.assertAlmostEqual(t["exit"], lvl * (1 - 0.0002), places=6)     # Level minus Slippage
        self.assertGreater(t["pnl"], 0)
        # +5 % minus Kosten (2 x 0.1 % Gebuehr, 2 x 0.02 % Slippage) auf den Einsatz
        self.assertAlmostEqual(t["r"], 0.05 - 0.0024 - 0.0004 * 1.05, delta=0.004)

    def test_no_close_just_below_take_profit(self):
        entry = self.db.positions()["SOLUSDT"]["entry"]
        self.candle(94.0, entry * 1.049, 93.0, 94.5)
        self.assertIn("SOLUSDT", self.db.positions())

    def test_gap_up_fills_at_open(self):
        self.candle(110.0, 111.0, 109.0, 110.5)
        t = self.db.trades(1)[0]
        self.assertEqual(t["reason"], "TP")
        self.assertAlmostEqual(t["exit"], 110.0 * (1 - 0.0002), places=6)

    def test_holds_past_24_candles_and_exits_by_time_at_72(self):
        for k in range(71):
            self.candle(94.0, 94.2, 93.8, 94.0)
            self.assertIn("SOLUSDT", self.db.positions(), f"zu frueh zu nach {k + 1} Kerzen")
        self.candle(94.0, 94.2, 93.8, 94.0)                 # 72. Kerze
        self.assertNotIn("SOLUSDT", self.db.positions())
        self.assertEqual(self.db.trades(1)[0]["reason"], "TIME")

    def test_no_stop_loss_even_after_a_deep_fall(self):
        self.candle(80.0, 80.5, 60.0, 62.0)
        self.assertIn("SOLUSDT", self.db.positions())

    def test_take_profit_beats_time_exit_on_the_last_candle(self):
        entry = self.db.positions()["SOLUSDT"]["entry"]
        for _ in range(71):
            self.candle(94.0, 94.2, 93.8, 94.0)
        self.candle(94.0, entry * 1.06, 93.8, 95.0)          # 72. Kerze, beruehrt auch +5 %
        self.assertEqual(self.db.trades(1)[0]["reason"], "TP")

    def test_cash_matches_trade_after_take_profit(self):
        entry = self.db.positions()["SOLUSDT"]["entry"]
        self.candle(94.0, entry * 1.06, 93.5, 95.0)
        t = self.db.trades(1)[0]
        self.assertAlmostEqual(self.ex.cash - 280, t["pnl"], places=6)


class TestStrategy3Unchanged(unittest.TestCase):
    def test_s3_has_no_take_profit(self):
        cfg = load_config(os.path.join(ROOT, "variants", "s3.yaml"))
        self.assertNotIn("tp_pct", cfg["params"]["dip_buy"])
        self.assertEqual(cfg["params"]["dip_buy"]["hold_bars"], 24)


if __name__ == "__main__":
    unittest.main()
