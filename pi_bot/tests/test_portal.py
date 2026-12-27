"""Tests der Sammel-Webseite (bot/portal.py): eine Seite, Auswahl per Dropdown, nur Ansicht, Kurs-Cache."""
import copy
import os
import re
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import portal
from bot.db import DB
from bot.execution import Feed
from bot.main import load_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class PortalCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.strats, self.dbs = [], {}
        for sid, label in portal.STRATS:
            cfg = load_config(os.path.join(ROOT, "variants", f"{sid}.yaml"))
            cfg["paths"] = {"db": f"{self.tmp}/{sid}.db", "log": f"{self.tmp}/{sid}.log", "journal_csv": f"{self.tmp}/{sid}.csv"}
            self.dbs[sid] = DB(cfg["paths"]["db"])
            self.dbs[sid].kv_set("status", "laeuft")
            self.dbs[sid].kv_set("heartbeat", int(time.time() * 1000))
            self.dbs[sid].add_equity(int(time.time() * 1000), 280.0)
            self.strats.append((sid, label, cfg))
        self.calls = []
        self._orig = Feed.closed_candles

        def fake(feed, sym, n=300):
            self.calls.append((feed.interval, sym, n))
            t0 = int(time.time() * 1000) // 3_600_000 * 3_600_000
            return [[t0 - (n - 1 - k) * 3_600_000, 100, 101, 99, 100.5, 1.0] for k in range(n)]
        Feed.closed_candles = fake
        self.client = portal.build_app(self.strats).test_client()

    def tearDown(self):
        Feed.closed_candles = self._orig


class TestOverview(PortalCase):
    def test_three_strategies_with_labels(self):
        r = self.client.get("/api/overview").get_json()
        self.assertEqual([x["id"] for x in r], ["a", "e", "s3", "s4"])
        self.assertEqual([x["label"] for x in r], ["Strategie 1", "Strategie 2", "Strategie 3", "Strategie 4"])
        for x in r:
            self.assertEqual(x["equity"], 280.0)
            self.assertEqual(x["capital"], 280)
            self.assertEqual(x["pnl_pct"], 0.0)
        self.assertEqual(r[2]["info"]["strategy"], "dip_buy")
        self.assertEqual(r[2]["info"]["hold_bars"], 24)
        self.assertFalse(r[2]["info"]["tp_pct"])
        self.assertEqual(r[3]["info"]["hold_bars"], 72)
        self.assertEqual(r[3]["info"]["tp_pct"], 5.0)

    def test_open_position_shows_up_in_right_strategy_only(self):
        self.dbs["s3"].upsert_position({"symbol": "SOLUSDT", "side": "long", "qty": 0.8, "entry": 70.0, "sl": 0.0, "tp": None,
                                        "risk_amt": 56.0, "fee_entry": 0.05, "entry_ts": 1_795_260_000_000,
                                        "mode": "paper", "eq_at_entry": 280.0})
        r = {x["id"]: x for x in self.client.get("/api/overview").get_json()}
        self.assertEqual(len(r["s3"]["positions"]), 1)
        self.assertEqual(r["a"]["positions"], [])
        self.assertEqual(r["e"]["positions"], [])


class TestReadOnlyAndProxy(PortalCase):
    def test_page_served(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Paper-Trading Bots", r.data)

    def test_no_write_endpoints(self):
        for url in ("/api/panic", "/api/resume", "/api/s/a/panic", "/api/s/e/resume"):
            self.assertIn(self.client.post(url).status_code, (404, 405))
        self.assertEqual(self.client.get("/api/s/a/panic").status_code, 404)

    def test_proxy_whitelist(self):
        self.assertEqual(self.client.get("/api/s/xx/trades").status_code, 404)
        self.assertEqual(self.client.get("/api/s/a/status").status_code, 404)    # nur trades/decisions/market/equity
        self.assertEqual(self.client.get("/api/s/s3/trades").status_code, 200)
        self.assertEqual(self.client.get("/api/s/e/equity").status_code, 200)

    def test_embedded_dashboards_are_readonly(self):
        self.assertEqual(os.environ.get("DASHBOARD_READONLY"), "1")


class TestCandles(PortalCase):
    def test_ranges_map_to_intervals(self):
        for rng, interval, n in (("day", "15", 96), ("week", "60", 168), ("month", "240", 180), ("all", "D", 730)):
            r = self.client.get(f"/api/candles?symbol=BTCUSDT&range={rng}").get_json()
            self.assertEqual(r["interval"], interval)
            self.assertEqual(len(r["candles"]), n)
            self.assertEqual(len(r["candles"][0]), 5)
        self.assertEqual([c[:2] for c in self.calls], [("15", "BTCUSDT"), ("60", "BTCUSDT"), ("240", "BTCUSDT"), ("D", "BTCUSDT")])

    def test_unknown_symbol_or_range_rejected(self):
        self.assertEqual(self.client.get("/api/candles?symbol=DOGEUSDT&range=day").status_code, 404)
        self.assertEqual(self.client.get("/api/candles?symbol=BTCUSDT&range=year").status_code, 404)
        self.assertEqual(self.client.get("/api/candles?symbol=BTCUSDT").status_code, 404)
        self.assertEqual(self.calls, [])

    def test_cache_avoids_repeated_exchange_calls(self):
        for _ in range(5):
            self.client.get("/api/candles?symbol=ETHUSDT&range=week")
        self.assertEqual(len(self.calls), 1)

    def test_exchange_failure_gives_503_not_crash(self):
        def boom(feed, sym, n=300):
            raise RuntimeError("netz weg")
        Feed.closed_candles = boom
        r = self.client.get("/api/candles?symbol=SOLUSDT&range=month")
        self.assertEqual(r.status_code, 503)

    def test_stale_cache_is_served_when_exchange_fails(self):
        self.client.get("/api/candles?symbol=BNBUSDT&range=day")
        portal.RANGES["day"] = ("15", 96, -1)            # Cache sofort abgelaufen
        try:
            def boom(feed, sym, n=300):
                raise RuntimeError("netz weg")
            Feed.closed_candles = boom
            r = self.client.get("/api/candles?symbol=BNBUSDT&range=day")
            self.assertEqual(r.status_code, 200)
        finally:
            portal.RANGES["day"] = ("15", 96, 120)


class TestPageScript(unittest.TestCase):
    def test_page_has_dropdown_ranges_and_chart_types(self):
        p = portal.PAGE
        for needle in ('id="sel"', "Übersicht", "['day','Tag']", "['week','Woche']", "['month','Monat']", "['all','Alle']",
                       "Kerzen", "Linie", "Zusammenfassung"):
            self.assertIn(needle, p)

    def test_script_syntax_if_node_available(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node nicht installiert")
        js = re.findall(r"<script>(.*?)</script>", portal.PAGE, re.S)[0]
        f = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False)
        f.write(js)
        f.close()
        r = subprocess.run([node, "--check", f.name], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
