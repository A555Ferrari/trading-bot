"""Tests fuer Strategie 3 (dip_buy): Signal, Einstieg, Zeit-Ausstieg nach 24 Kerzen, 1 Position pro Coin, Kosten.
Paper-Modus mit Fake-Datenfeed (1h-Kerzen), kein Netz, keine Boerse."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import strategy as S
from bot.db import DB
from bot.execution import PaperExecutor
from bot.main import Bot, load_config
from bot.risk import RiskManager

STEP = 3_600_000
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = S.DEFAULTS["dip_buy"]


def flat(n=150, px=100.0, end_ts=None):
    end_ts = end_ts if end_ts is not None else (int(time.time() * 1000) // STEP) * STEP - STEP
    return [[end_ts - (n - 1 - i) * STEP, px, px + 0.1, px - 0.1, px, 1.0] for i in range(n)]


def with_dip(drop_pct=6.0, **kw):
    """Flache Serie; die letzte Kerze schliesst drop_pct % unter dem Schluss 3 Kerzen davor."""
    cs = flat(**kw)
    last = cs[-1]
    c = 100.0 * (1 - drop_pct / 100.0)
    last[1], last[2], last[3], last[4] = 100.0, 100.0, c - 0.1, c
    return cs


class FakeFeed:
    step = STEP

    def __init__(self, spread=0.0004):
        self.data, self.spread = {}, spread

    def closed_candles(self, sym, n=300):
        return list(self.data[sym])[-n:]

    def quote(self, sym):
        c = self.data[sym][-1][4]
        return c * (1 - self.spread / 2), c * (1 + self.spread / 2)

    def push(self, sym, px):
        ts = self.data[sym][-1][0] + STEP
        self.data[sym].append([ts, px, px + 0.05, px - 0.05, px, 1.0])


def ind(closes):
    return {"c": list(closes)}


class TestSignal(unittest.TestCase):
    def test_exactly_five_percent_triggers(self):
        self.assertEqual(S.signal(ind([100, 100, 100, 95.0]), 3, P, False), "long")

    def test_less_than_five_percent_does_not(self):
        self.assertIsNone(S.signal(ind([100, 100, 100, 95.1]), 3, P, False))

    def test_compares_against_close_three_candles_back(self):
        # -6 % gegenueber 2 Kerzen davor, aber nur -3 % gegenueber 3 Kerzen davor -> kein Signal
        self.assertIsNone(S.signal(ind([97, 101, 100, 95.0]), 3, P, False))
        self.assertEqual(S.signal(ind([102, 101, 100, 96.0]), 3, P, False), "long")   # 96/102 = -5.9 %
        self.assertIsNone(S.signal(ind([100, 101, 102, 96.0]), 3, P, False))          # 96/100 = -4 %

    def test_too_few_candles(self):
        self.assertIsNone(S.signal(ind([100, 90]), 1, P, False))

    def test_rising_price_never_signals(self):
        self.assertIsNone(S.signal(ind([100, 101, 103, 108]), 3, P, False))

    def test_time_exit_boundary(self):
        entry_ts = 1_000 * STEP
        # Einstiegskerze beginnt bei entry_ts; nach 24 geschlossenen Kerzen ist die letzte bei entry_ts + 23 STEP
        self.assertFalse(S.time_exit(P, entry_ts, entry_ts + 22 * STEP, STEP))
        self.assertTrue(S.time_exit(P, entry_ts, entry_ts + 23 * STEP, STEP))

    def test_trend_strategies_unchanged(self):
        self.assertEqual(S.DEFAULTS["sma_trend"].n_out, 100)
        self.assertFalse(S.time_exit(S.DEFAULTS["sma_trend"], 0, 10 ** 12, STEP))


class DipCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = load_config(os.path.join(ROOT, "variants", "s3.yaml"))
        self.cfg["paths"] = {"db": f"{self.tmp}/bot.db", "log": f"{self.tmp}/bot.log",
                             "journal_csv": f"{self.tmp}/journal.csv"}
        self.db = DB(self.cfg["paths"]["db"])
        self.feed = FakeFeed()
        for s in self.cfg["symbols"]:
            self.feed.data[s] = flat()
        self.feed.data["SOLUSDT"] = with_dip()
        self.msgs = []
        co = self.cfg["costs"]
        self.ex = PaperExecutor(self.db, self.feed, self.cfg["capital_usdt"], co["taker_fee_spot"], co["slippage"])
        self.bot = Bot(self.cfg, self.db, self.feed, self.ex, notify_fn=self.msgs.append)

    def tick_flat(self, sym="SOLUSDT", px=94.0):
        """Eine neue Kerze fuer alle Coins (SOL auf px, Rest flach), dann ein Bot-Schritt."""
        for s in self.cfg["symbols"]:
            self.feed.push(s, px if s == sym else 100.0)
        return self.bot.tick()


class TestEntry(DipCase):
    def test_config_is_s3(self):
        self.assertEqual(self.cfg["strategy"], "dip_buy")
        self.assertEqual(self.cfg["interval"], "60")
        self.assertEqual(self.cfg["capital_usdt"], 280)
        self.assertEqual(len(self.cfg["symbols"]), 5)
        self.assertEqual(self.cfg["risk"]["max_drawdown_pct"], 20.0)
        self.assertEqual(self.cfg["costs"]["taker_fee_spot"], 0.001)
        self.assertEqual(self.cfg["costs"]["slippage"], 0.0002)

    def test_dip_opens_one_position_only_in_that_coin(self):
        self.assertEqual(self.bot.tick(), "ok")
        pos = self.db.positions()
        self.assertEqual(list(pos), ["SOLUSDT"])
        p = pos["SOLUSDT"]
        self.assertEqual(p["sl"], 0.0)                              # kein Stop-Loss
        self.assertLessEqual(p["qty"] * p["entry"], 280 / 5 + 1e-6)    # Konto / 5 pro Coin
        self.assertGreater(p["qty"] * p["entry"], 0.95 * 280 / 5)

    def test_entry_price_includes_spread_and_slippage(self):
        self.bot.tick()
        p = self.db.positions()["SOLUSDT"]
        ask = 94.0 * (1 + 0.0004 / 2)
        self.assertAlmostEqual(p["entry"], ask * (1 + 0.0002), places=6)

    def test_no_dip_no_trade(self):
        self.feed.data["SOLUSDT"] = flat()
        self.bot.tick()
        self.assertEqual(self.db.positions(), {})

    def test_same_candle_not_processed_twice(self):
        self.bot.tick()
        self.bot.tick()
        opens = [d for d in self.db.decisions(50) if d["event"] == "OPEN"]
        self.assertEqual(len(opens), 1)

    def test_no_second_position_while_open_even_on_new_dip(self):
        self.bot.tick()
        qty0 = self.db.positions()["SOLUSDT"]["qty"]
        self.tick_flat(px=88.0)                  # noch ein Dip (-12 % ggue. 3 Kerzen davor), Position offen
        self.assertEqual(len(self.db.positions()), 1)
        self.assertEqual(self.db.positions()["SOLUSDT"]["qty"], qty0)
        opens = [d for d in self.db.decisions(50) if d["event"] == "OPEN"]
        self.assertEqual(len(opens), 1)

    def test_five_coins_dip_together_each_gets_one_fifth(self):
        for s in self.cfg["symbols"]:
            self.feed.data[s] = with_dip()
        self.bot.tick()
        pos = self.db.positions()
        self.assertEqual(len(pos), 5)
        total = sum(p["qty"] * p["entry"] for p in pos.values())
        self.assertLessEqual(total, 280.0)
        self.assertGreater(self.ex.cash, -1e-6)

    def test_not_allowed_in_live_mode(self):
        class Live(PaperExecutor):
            mode = "live"
        with self.assertRaises(ValueError):
            Bot(self.cfg, self.db, self.feed, Live(self.db, self.feed, 280, 0.001, 0.0002), notify_fn=self.msgs.append)


class TestHoldAndExit(DipCase):
    def test_closes_after_24_candles_not_before(self):
        self.bot.tick()
        for k in range(23):
            self.tick_flat(px=94.0)
            self.assertIn("SOLUSDT", self.db.positions(), f"zu frueh geschlossen nach {k + 1} Kerzen")
        self.tick_flat(px=94.0)                  # 24. Kerze nach dem Einstieg
        self.assertNotIn("SOLUSDT", self.db.positions())
        self.assertEqual(self.db.trades(1)[0]["reason"], "TIME")

    def test_exit_ignores_price_no_stop_loss(self):
        self.bot.tick()
        self.tick_flat(px=70.0)                  # Kurs bricht weiter ein: kein Stop, Position bleibt bis zum Zeit-Ausstieg
        self.assertIn("SOLUSDT", self.db.positions())

    def test_round_trip_costs_flat_price(self):
        self.bot.tick()
        for _ in range(24):
            self.tick_flat(px=94.0)
        t = self.db.trades(1)[0]
        self.assertLess(t["pnl"], 0)             # Kurs unveraendert -> nur Kosten
        notional = t["qty"] * t["entry"]
        # Spread 0.04 % + 2 x Slippage 0.02 % + 2 x Gebuehr 0.1 % = ca. 0.28 % vom Einsatz
        self.assertAlmostEqual(-t["pnl"] / notional, 0.0004 + 2 * 0.0002 + 2 * 0.001, delta=0.0003)
        # Papierkonto stimmt mit dem Trade ueberein
        self.assertAlmostEqual(self.ex.cash - 280, t["pnl"], places=6)

    def test_profit_when_price_recovers(self):
        self.bot.tick()
        for k in range(24):
            self.tick_flat(px=94.0 if k < 23 else 100.0)
        t = self.db.trades(1)[0]
        self.assertGreater(t["pnl"], 0)
        self.assertGreater(t["r"], 0.04)         # r = Rendite auf den Einsatz, ca. +6 % minus Kosten

    def test_can_reenter_after_exit(self):
        self.bot.tick()
        for _ in range(24):
            self.tick_flat(px=94.0)
        self.assertEqual(self.db.positions(), {})
        for _ in range(3):                        # Kurs erholt sich auf 100 ...
            self.tick_flat(px=100.0)
        self.assertEqual(self.db.positions(), {})
        self.tick_flat(px=94.0)                   # ... und faellt wieder um 6 % -> neuer Einstieg
        self.assertIn("SOLUSDT", self.db.positions())


class TestKillSwitch(unittest.TestCase):
    def test_kill_at_20_percent_below_peak(self):
        cfg = load_config(os.path.join(ROOT, "variants", "s3.yaml"))
        from bot.main import risk_config
        rm = RiskManager(risk_config(cfg), 280.0)
        self.assertEqual(rm.update(1_000_000, 230.0), [])      # -17.9 %
        self.assertIn("KILL_SWITCH", rm.update(2_000_000, 224.0))   # -20 %
        self.assertTrue(rm.killed)


if __name__ == "__main__":
    unittest.main()
