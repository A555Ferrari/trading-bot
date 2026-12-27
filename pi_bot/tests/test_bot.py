"""Tests der Bot-Laufzeit im Paper-Modus mit einem Fake-Datenfeed (kein Netz, keine Boerse)."""
import copy
import json
import math
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.db import DB
from bot.execution import PaperExecutor
from bot.main import Bot, check_gate, load_config

STEP = 4 * 3_600_000
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def series(n=200, base=100.0, breakout=True, end_ts=None):
    """Ruhige Schwingung um `base`; die letzte Kerze bricht (optional) deutlich nach oben aus."""
    end_ts = end_ts if end_ts is not None else (int(time.time() * 1000) // STEP) * STEP - STEP
    cs, prev = [], base
    for i in range(n):
        c = base + math.sin(i / 5.0) * 0.5
        if breakout and i == n - 1:
            c = base + 3.0
        o = prev
        cs.append([end_ts - (n - 1 - i) * STEP, o, max(o, c) + 0.3, min(o, c) - 0.3, c, 1.0])
        prev = c
    return cs


class FakeFeed:
    step = STEP

    def __init__(self, bid_ask_spread=0.0004):
        self.data, self.spread = {}, bid_ask_spread

    def closed_candles(self, sym, n=300):
        return list(self.data[sym])[-n:]

    def quote(self, sym):
        c = self.data[sym][-1][4]
        return c * (1 - self.spread / 2), c * (1 + self.spread / 2)

    def push(self, sym, o, h, l, c):
        self.data[sym].append([self.data[sym][-1][0] + STEP, o, h, l, c, 1.0])


class BotCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = load_config(os.path.join(ROOT, "config.yaml"))
        self.cfg["paths"] = {"db": f"{self.tmp}/bot.db", "log": f"{self.tmp}/bot.log",
                             "journal_csv": f"{self.tmp}/journal.csv"}
        self.cfg["mode"] = "paper"
        self.cfg["capital_usdt"] = 55.0        # Testwerte unabhaengig von der echten Config
        self.cfg["strategy"] = "donchian"      # die Testserien sind fuer den Ausbruch gebaut; sma_trend hat eigene Tests unten
        self.db = DB(self.cfg["paths"]["db"])
        self.feed = FakeFeed()
        self.feed.data["BTCUSDT"] = series()
        self.feed.data["ETHUSDT"] = series(breakout=False)
        self.msgs = []
        self.mk()

    def mk(self):
        co = self.cfg["costs"]
        self.ex = PaperExecutor(self.db, self.feed, self.cfg["capital_usdt"], co["taker_fee_spot"], co["slippage"])
        self.bot = Bot(self.cfg, self.db, self.feed, self.ex, notify_fn=self.msgs.append)


class TestEntryAndStops(BotCase):
    def test_entry_risk_is_about_one_percent_and_stop_is_below(self):
        self.assertEqual(self.bot.tick(), "ok")
        pos = self.db.positions()["BTCUSDT"]
        self.assertEqual(len(self.db.positions()), 1)
        self.assertLess(pos["sl"], pos["entry"])
        eq0 = self.cfg["capital_usdt"]
        self.assertGreater(pos["risk_amt"], 0.0085 * eq0)
        self.assertLessEqual(pos["risk_amt"], 0.0101 * eq0)
        # Notional-Deckel: max. 50% vom Konto pro Position (Spot, 2 Positionen)
        self.assertLessEqual(pos["qty"] * pos["entry"], 0.5 * eq0 + 1e-6)

    def test_same_candle_is_not_processed_twice(self):
        self.bot.tick()
        self.bot.tick()
        opens = [d for d in self.db.decisions(50) if d["event"] == "OPEN"]
        self.assertEqual(len(opens), 1)

    def test_trailing_stop_only_moves_up_then_stop_hit(self):
        self.bot.tick()
        sl0 = self.db.positions()["BTCUSDT"]["sl"]
        self.feed.push("BTCUSDT", 103.0, 107.2, 102.8, 107.0)     # Kurs steigt
        self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
        self.bot.tick()
        sl1 = self.db.positions()["BTCUSDT"]["sl"]
        self.assertGreater(sl1, sl0)
        self.feed.push("BTCUSDT", 106.0, 106.2, 104.0, 105.0)     # kleiner Ruecksetzer, Stop darf nicht fallen
        self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
        self.bot.tick()
        self.assertGreaterEqual(self.db.positions()["BTCUSDT"]["sl"], sl1)
        sl2 = self.db.positions()["BTCUSDT"]["sl"]
        self.feed.push("BTCUSDT", 105.0, 105.1, sl2 - 1.0, sl2 - 0.5)   # Stop wird gerissen
        self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
        self.bot.tick()
        self.assertNotIn("BTCUSDT", self.db.positions())
        t = self.db.trades(1)[0]
        self.assertEqual(t["reason"], "SL")
        self.assertAlmostEqual(t["exit"], sl2 * (1 - self.cfg["costs"]["slippage"]), places=6)
        self.assertTrue(os.path.exists(self.cfg["paths"]["journal_csv"]))

    def test_gap_below_stop_fills_at_open(self):
        self.bot.tick()
        sl = self.db.positions()["BTCUSDT"]["sl"]
        self.feed.push("BTCUSDT", sl - 2.0, sl - 1.5, sl - 3.0, sl - 2.5)
        self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
        self.bot.tick()
        t = self.db.trades(1)[0]
        self.assertLess(t["exit"], sl)                           # schlechter als der Stop
        self.assertAlmostEqual(t["exit"], (sl - 2.0) * (1 - self.cfg["costs"]["slippage"]), places=6)

    def test_exit_signal_below_10_day_low(self):
        self.bot.tick()
        self.db.update_stop("BTCUSDT", 90.0)   # Stop bewusst weit weg, damit nur das Ausstiegssignal greift
        sl = 90.0
        px = 99.0   # unter dem 60-Kerzen-Tief (~99.5), aber ueber dem Stop
        self.assertGreater(px, sl)
        self.feed.push("BTCUSDT", 103, 103.1, px - 0.1, px)
        self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
        self.bot.tick()
        self.assertNotIn("BTCUSDT", self.db.positions())
        self.assertEqual(self.db.trades(1)[0]["reason"], "EXIT_SIGNAL")


class TestGuards(BotCase):
    def test_stale_data_blocks_trading(self):
        self.feed.data["BTCUSDT"] = series(end_ts=int(time.time() * 1000) - 10 * 86_400_000)
        self.bot.tick()
        self.assertEqual(self.db.positions(), {})
        self.assertTrue(any(d["event"] == "STALE_DATA" for d in self.db.decisions(20)))

    def test_wide_spread_skips_entry(self):
        self.feed.spread = 0.01      # 1% Spread
        self.bot.tick()
        self.assertEqual(self.db.positions(), {})
        self.assertTrue(any("spread" in d["detail"] for d in self.db.decisions(20)))

    def test_no_correlated_double_when_disabled(self):
        self.cfg["risk"]["allow_correlated_double"] = False
        self.feed.data["ETHUSDT"] = series()                     # beide brechen aus
        self.mk()
        self.bot.tick()
        self.assertEqual(len(self.db.positions()), 1)

    def test_both_open_when_allowed(self):
        self.cfg["risk"]["allow_correlated_double"] = True
        self.feed.data["ETHUSDT"] = series()
        self.mk()
        self.bot.tick()
        self.assertEqual(len(self.db.positions()), 2)

    def test_manual_stop_flattens_and_halts(self):
        self.bot.tick()
        self.assertEqual(len(self.db.positions()), 1)
        self.db.kv_set("manual_stop", True)
        self.assertEqual(self.bot.tick(), "stopped")
        self.assertEqual(self.db.positions(), {})
        self.assertEqual(self.db.trades(1)[0]["reason"], "MANUAL")

    def test_kill_switch_flattens_and_stays_off(self):
        self.bot.tick()                                          # Position offen, Peak ~55
        self.db.kv_set("paper_cash", 15.0)                       # Konto faellt ueber 15% unter den Peak
        self.assertEqual(self.bot.tick(), "killed")
        self.assertEqual(self.db.positions(), {})
        self.assertEqual(self.db.kv_get("status"), "KILL-SWITCH")
        self.assertTrue(any("KILL-SWITCH" in m for m in self.msgs))
        self.feed.push("BTCUSDT", 103, 110, 103, 109)            # neuer Ausbruch
        self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
        self.assertEqual(self.bot.tick(), "killed")
        self.assertEqual(self.db.positions(), {})

    def test_daily_loss_limit_blocks_new_entries(self):
        self.feed.data["BTCUSDT"] = series(breakout=False)
        self.bot.tick()                                          # legt Tagesstart-Equity fest
        self.db.kv_set("paper_cash", 53.0)                       # -3.6% am selben Tag
        self.bot.tick()
        self.assertTrue(self.bot.rm.blocked()[0])
        self.assertTrue(any("Tages-Verlustlimit" in m for m in self.msgs))
        self.feed.push("BTCUSDT", 100, 104, 100, 103.5)          # Ausbruch waehrend Pause
        self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
        self.bot.tick()
        self.assertEqual(self.db.positions(), {})

    def test_restart_keeps_positions_and_risk_state(self):
        self.bot.tick()
        peak = self.bot.rm.peak_equity
        self.mk()                                                # "Neustart": neuer Bot, gleiche DB
        self.assertEqual(len(self.db.positions()), 1)
        self.assertEqual(self.bot.rm.peak_equity, peak)
        self.bot.tick()                                          # gleiche Kerze -> keine zweite Position
        self.assertEqual(len(self.db.positions()), 1)

    def test_errors_do_not_crash_tick(self):
        class Broken(FakeFeed):
            def closed_candles(self, sym, n=300):
                raise RuntimeError("API down")
        self.feed = Broken()
        self.feed.data = {"BTCUSDT": series(), "ETHUSDT": series()}
        self.mk()
        self.assertIn(self.bot.tick(), ("ok", "error"))
        self.assertEqual(self.db.positions(), {})
        self.assertTrue(any(d["event"] == "ERROR" for d in self.db.decisions(20)))


class TestGate(unittest.TestCase):
    def test_gate(self):
        cfg = {"strategy": "donchian", "market": "spot", "interval": "240"}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "results.json")
            self.assertFalse(check_gate(cfg, p)[0])                       # Datei fehlt
            with open(p, "w") as f:
                json.dump([{"strategy": "donchian", "market": "spot", "interval": "240", "gate": "GO (nur ...)"}], f)
            self.assertTrue(check_gate(cfg, p)[0])
            with open(p, "w") as f:
                json.dump([{"strategy": "donchian", "market": "spot", "interval": "240", "gate": "NO-GO: PF"}], f)
            self.assertFalse(check_gate(cfg, p)[0])
            with open(p, "w") as f:
                json.dump([{"strategy": "ema_cross", "market": "spot", "gate": "GO"}], f)
            self.assertFalse(check_gate(cfg, p)[0])                       # andere Strategie zaehlt nicht


class TestDonchianBacktestLogic(unittest.TestCase):
    def test_signal_and_exit(self):
        from bot import strategy as S
        x = S.build_indicators(series(), 500, 10, 90)
        p = S.DEFAULTS["donchian"]
        self.assertEqual(S.signal(x, len(x["c"]) - 1, p, False), "long")
        self.assertIsNone(S.signal(x, len(x["c"]) - 2, p, False))
        self.assertFalse(S.exit_signal(x, len(x["c"]) - 1, p, "long"))
        sl, tp, d = S.stops(100.0, 1.0, "long", p)
        self.assertEqual((sl, tp, d), (97.0, None, 3.0))                  # kein festes Take-Profit


if __name__ == "__main__":
    unittest.main()


class TestOutageResilience(BotCase):
    def test_stop_hit_during_outage_is_caught_on_restart(self):
        """Bot ist 3 Kerzen lang offline (Strom/WLAN); der Stop wurde in der ersten verpassten Kerze gerissen."""
        self.bot.tick()
        pos = self.db.positions()["BTCUSDT"]
        sl = pos["sl"]
        self.feed.push("BTCUSDT", 103, 103.2, sl - 2.0, sl - 1.0)    # Stop gerissen
        self.feed.push("BTCUSDT", sl - 1.0, 101, sl - 1.5, 100.5)    # danach leichte Erholung (kein neuer Ausbruch)
        self.feed.push("BTCUSDT", 100.5, 101, 100.0, 100.6)
        for _ in range(3):
            self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
        self.bot.tick()
        self.assertNotIn("BTCUSDT", self.db.positions())
        self.assertEqual(self.db.trades(1)[0]["reason"], "SL")
        self.assertTrue(any(d["event"] == "CATCHUP" for d in self.db.decisions(50)))

    def test_no_new_entry_on_old_signals_after_outage(self):
        self.feed.data["BTCUSDT"] = series(breakout=False)
        self.feed.data["ETHUSDT"] = series(breakout=False)
        self.bot.tick()
        self.feed.push("BTCUSDT", 100, 103.5, 99.8, 103.0)           # Ausbruch in einer verpassten Kerze
        self.feed.push("BTCUSDT", 103, 103.3, 102.5, 103.0)
        self.feed.push("BTCUSDT", 103, 103.3, 102.5, 103.0)
        for _ in range(3):
            self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
        self.bot.tick()
        self.assertEqual([d for d in self.db.decisions(50) if d["event"] == "OPEN"], [])

    def test_first_start_does_not_replay_history(self):
        self.bot.tick()
        self.assertFalse(any(d["event"] == "CATCHUP" for d in self.db.decisions(50)))

    def test_survives_total_network_outage_and_recovers(self):
        class Down(FakeFeed):
            up = False

            def closed_candles(self, sym, n=300):
                if not self.up:
                    raise ConnectionError("WLAN weg")
                return super().closed_candles(sym, n)
        d = Down()
        d.data = self.feed.data
        self.feed = d
        self.mk()
        for _ in range(5):
            self.bot.tick()                                          # darf nie crashen
        self.assertEqual(self.db.positions(), {})
        d.up = True
        self.bot.tick()
        self.assertIn("BTCUSDT", self.db.positions())                # nach der Rueckkehr normal weiter


class TestSymbolWhitelist(BotCase):
    def test_unknown_coin_is_rejected(self):
        self.cfg["symbols"] = ["BTCUSDT", "RUGPULLUSDT"]
        with self.assertRaises(ValueError):
            Bot(self.cfg, self.db, self.feed, self.ex, notify_fn=self.msgs.append)


class TestSmaTrendBot(BotCase):
    def setUp(self):
        super().setUp()
        from bot import strategy as S
        self.cfg["strategy"] = "sma_trend"
        # Kurs faellt lange und dreht dann nach oben, bis SMA10 die SMA100 auf der letzten Kerze kreuzt
        end = (int(time.time() * 1000) // STEP) * STEP - STEP
        closes = [100 - i * 0.1 for i in range(150)]
        while True:
            closes.append(closes[-1] + 1.5)
            n = len(closes)
            cs, prev = [], closes[0]
            for k, c in enumerate(closes):
                cs.append([end - (n - 1 - k) * STEP, prev, max(prev, c) + 0.2, min(prev, c) - 0.2, c, 1.0])
                prev = c
            x = S.build_indicators(cs)
            if S.signal(x, n - 1, S.DEFAULTS["sma_trend"], False) == "long" or n > 400:
                break
        self.assertEqual(S.signal(x, n - 1, S.DEFAULTS["sma_trend"], False), "long")
        self.feed.data["BTCUSDT"] = cs
        self.feed.data["ETHUSDT"] = series(breakout=False)
        self.mk()

    def test_cross_opens_position_with_stop(self):
        self.bot.tick()
        pos = self.db.positions().get("BTCUSDT")
        self.assertIsNotNone(pos)
        self.assertLess(pos["sl"], pos["entry"])
        self.assertAlmostEqual(pos["risk_amt"] / self.bot._equity(), 0.01, delta=0.003)

    def test_opposite_cross_closes(self):
        self.bot.tick()
        self.db.update_stop("BTCUSDT", 1.0)                          # Stop weit weg und kein Nachziehen: nur das Gegen-Signal soll greifen
        self.bot.p = self.bot.p.with_(trail=False)
        last = self.feed.data["BTCUSDT"][-1][4]
        for k in range(1, 60):
            c = last - k * 3.0
            self.feed.push("BTCUSDT", c + 3.0, c + 3.2, c - 0.2, c)
            self.feed.push("ETHUSDT", 100, 100.4, 99.7, 100.1)
            self.bot.tick()
            if "BTCUSDT" not in self.db.positions():
                break
        self.assertNotIn("BTCUSDT", self.db.positions())
        self.assertEqual(self.db.trades(1)[0]["reason"], "EXIT_SIGNAL")


class TestReport(BotCase):
    def test_report_flags_short_run_and_counts_events(self):
        from bot import report
        self.bot.tick()
        o = report.evaluate(self.db)
        self.assertEqual(o["open_positions"], ["BTCUSDT"])
        names = {n: ok for n, ok, _ in o["checks"]}
        self.assertFalse(names["Laufzeit mindestens 14 Tage"])      # gerade erst gestartet
        self.assertTrue(names["Kein Kill-Switch ausgeloest"])
        self.assertIn("NICHT bereit", report.render(o))

    def test_report_ready_after_clean_two_weeks(self):
        from bot import report
        now = int(time.time() * 1000)
        for k in range(14 * 24 * 6 + 1):                           # 14 Tage, alle 10 Minuten ein Herzschlag
            self.db.add_equity(now - (14 * 24 * 6 - k) * 600_000, 280.0)
        self.db.kv_set("heartbeat", now - 60_000)
        self.db.kv_set("status", "laeuft")
        o = report.evaluate(self.db, now)
        self.assertTrue(all(ok for _, ok, _ in o["checks"]), o["checks"])
        self.assertIn("bereit fuer Testnet", report.render(o))

    def test_report_detects_outage_gap(self):
        from bot import report
        now = int(time.time() * 1000)
        for k in range(14 * 24 * 6 + 1):
            ts = now - (14 * 24 * 6 - k) * 600_000
            if 100 < k < 130:
                continue                                           # 5 Stunden Ausfall
            self.db.add_equity(ts, 280.0)
        self.db.kv_set("heartbeat", now - 60_000)
        o = report.evaluate(self.db, now)
        self.assertFalse({n: ok for n, ok, _ in o["checks"]}["Keine Luecken > 2 h"])


class TestVariantsConfig(unittest.TestCase):
    """Strategie 1 (variants/a.yaml) und Strategie 2 (variants/e.yaml): Konfig laesst sich laden, nur erlaubte Coins."""

    def _load(self, name):
        import os
        from bot import main as M
        from bot.backtest import load_cfg
        p = os.path.join(os.path.dirname(os.path.dirname(__file__)), "variants", name)
        cfg = load_cfg(p)
        return cfg, M

    def test_strategie_1(self):
        cfg, M = self._load("a.yaml")
        self.assertEqual(cfg["strategy"], "sma_trend")
        self.assertEqual(cfg["risk"]["risk_per_trade_pct"], 1.0)
        self.assertTrue(set(cfg["symbols"]) <= set(M.ALLOWED_SYMBOLS))

    def test_strategie_2(self):
        cfg, M = self._load("e.yaml")
        self.assertEqual(cfg["strategy"], "sma_trend")
        self.assertEqual(cfg["market"], "spot")
        self.assertEqual(cfg["mode"], "paper")
        self.assertEqual(cfg["risk"]["risk_per_trade_pct"], 3.0)
        self.assertEqual(cfg["risk"]["max_open_positions"], 5)
        self.assertEqual(cfg["params"]["sma_trend"]["n_out"], 200)
        self.assertEqual(len(cfg["symbols"]), 5)
        self.assertTrue(set(cfg["symbols"]) <= set(M.ALLOWED_SYMBOLS))
        for s in cfg["symbols"]:
            self.assertIn(s, cfg["exchange_limits"])


class TestSummaryAndReadonly(unittest.TestCase):
    def setUp(self):
        import tempfile
        from bot.db import DB
        self.tmp = tempfile.mkdtemp()
        self.db = DB(self.tmp + "/t.db")
        now = 1_800_000_000_000
        self.now = now
        self.db.add_equity(now - 2 * 86_400_000, 280.0)
        self.db.add_equity(now - 3_600_000, 290.0)
        self.db.add_equity(now - 60_000, 285.0)
        self.db.kv_set("status", "laeuft")
        self.db.kv_set("heartbeat", now - 120_000)

    def test_summary(self):
        from bot.summary import summarize, sentence
        s = summarize(self.db, "Strategie 2", self.now)
        self.assertEqual(s["equity"], 285.0)
        self.assertAlmostEqual(s["total_pct"], 5 / 280 * 100, places=3)
        self.assertAlmostEqual(s["drawdown_pct"], 5 / 290 * 100, places=3)
        self.assertEqual(s["heartbeat_min"], 2)
        self.assertTrue(s["ok"])
        self.assertIn("Strategie 2: Konto 285.00 USDT", sentence(s))
        self.assertIn("keine Position", sentence(s))

    def test_summary_warns_on_stale_heartbeat(self):
        from bot.summary import summarize, sentence
        self.db.kv_set("heartbeat", self.now - 3_600_000)
        s = summarize(self.db, "Bot", self.now)
        self.assertFalse(s["ok"])
        self.assertIn("ACHTUNG", sentence(s))

    def test_dashboard_readonly_blocks_panic_even_with_token(self):
        import os
        from bot.dashboard import create_app
        cfg = {"paths": {"db": self.tmp + "/t.db"}}
        os.environ["DASHBOARD_TOKEN"] = "geheim"
        os.environ["DASHBOARD_READONLY"] = "1"
        try:
            c = create_app(cfg, self.db).test_client()
            r = c.post("/api/panic", headers={"X-Token": "geheim"})
            self.assertEqual(r.status_code, 403)
            self.assertFalse(self.db.kv_get("manual_stop"))
            self.assertTrue(c.get("/api/status").get_json()["readonly"])
        finally:
            del os.environ["DASHBOARD_READONLY"]
            del os.environ["DASHBOARD_TOKEN"]

    def test_dashboard_normal_panic_with_token(self):
        import os
        from bot.dashboard import create_app
        os.environ["DASHBOARD_TOKEN"] = "geheim"
        try:
            c = create_app({"paths": {"db": self.tmp + "/t.db"}}, self.db).test_client()
            self.assertEqual(c.post("/api/panic", headers={"X-Token": "falsch"}).status_code, 403)
            self.assertEqual(c.post("/api/panic", headers={"X-Token": "geheim"}).status_code, 200)
            self.assertTrue(self.db.kv_get("manual_stop"))
            self.assertFalse(c.get("/api/status").get_json()["readonly"])
        finally:
            del os.environ["DASHBOARD_TOKEN"]

    def test_dashboard_readonly_page_has_no_panic_markup(self):
        import os
        from bot.dashboard import create_app
        cfg = {"paths": {"db": self.tmp + "/t.db"}}
        os.environ["DASHBOARD_READONLY"] = "1"
        try:
            html = create_app(cfg, self.db).test_client().get("/").get_data(as_text=True)
        finally:
            del os.environ["DASHBOARD_READONLY"]
        for marker in ('id="ctl"', "api/'+a", "DASHBOARD_TOKEN", "X-Token", "Notstopp auslösen"):
            self.assertNotIn(marker, html)
        normal = create_app(cfg, self.db).test_client().get("/").get_data(as_text=True)
        self.assertIn('id="ctl"', normal)
        self.assertIn("X-Token", normal)

    def test_dashboard_unrealized_pnl(self):
        from bot.dashboard import create_app
        self.db.kv_set("paper_cash", 100.0)
        self.db.upsert_position({"symbol": "BTCUSDT", "side": "long", "qty": 2.0, "entry": 90.0, "sl": 80.0,
                                 "tp": None, "risk_amt": 20.0, "fee_entry": 0.1, "entry_ts": self.now - 1000,
                                 "mode": "paper", "eq_at_entry": 280.0})
        s = create_app({"paths": {"db": self.tmp + "/t.db"}}, self.db).test_client().get("/api/status").get_json()
        self.assertAlmostEqual(s["mkt_value"], 185.0)      # Kontostand 285 minus Bargeld 100
        self.assertAlmostEqual(s["unrealized"], 5.0)       # 185 minus Einstiegswert 180

    def test_dashboard_market_endpoint_is_non_blocking(self):
        from bot.dashboard import create_app
        c = create_app({"paths": {"db": self.tmp + "/t.db"}}, self.db).test_client()
        r = c.get("/api/market").get_json()
        self.assertIn("coins", r)
        self.assertEqual(r["n_in"], 10)

    def test_dashboard_status_and_chart(self):
        from bot.dashboard import create_app
        c = create_app({"paths": {"db": self.tmp + "/t.db"}}, self.db).test_client()
        s = c.get("/api/status").get_json()
        self.assertEqual(s["equity"], 285.0)
        self.assertAlmostEqual(s["drawdown_pct"], 5 / 290 * 100, places=3)
        ch = c.get("/api/chart?h=0").get_json()
        self.assertEqual(ch["points"][0]["equity"], 280.0)
        self.assertEqual(ch["points"][-1]["equity"], 285.0)
        self.assertEqual(c.get("/api/chart?h=bogus").status_code, 200)
        self.assertEqual(s["since"], self.now - 2 * 86_400_000)
        self.assertEqual(s["costs"]["fees"], 0)
        self.assertAlmostEqual(s["costs"]["fee_rate"], 0.001)
