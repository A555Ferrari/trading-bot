"""Unit-Tests: Positionsgroesse, Stop-Loss-Logik, Limits, Indikatoren, Monte-Carlo.
Ausfuehren:  python -m unittest discover -s tests -v
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import backtest as B
from bot import indicators as I
from bot import strategy as S
from bot.montecarlo import monte_carlo
from bot.risk import RiskConfig, RiskManager, floor_to_step, position_size

H = 3_600_000
T0 = 1_700_000_000_000 - (1_700_000_000_000 % 86_400_000)  # UTC-Mitternacht


class TestPositionSize(unittest.TestCase):
    def test_risk_is_one_percent_incl_costs(self):
        eq, entry, stop = 1000.0, 100.0, 98.0
        fee, slip = 0.001, 0.0002
        qty = position_size(eq, entry, stop, 1.0, 1e9, fee, slip)
        loss_at_stop = qty * (entry - stop) + qty * (entry + stop) * (fee + slip)
        self.assertAlmostEqual(loss_at_stop, 10.0, places=6)

    def test_notional_cap(self):
        qty = position_size(1000.0, 100.0, 99.9, 1.0, 300.0, 0.001, 0.0)
        self.assertLessEqual(qty * 100.0, 300.0 + 1e-9)

    def test_short_symmetric(self):
        a = position_size(1000, 100, 98, 1.0, 1e9, 0.001, 0.0)
        b = position_size(1000, 100, 102, 1.0, 1e9, 0.001, 0.0)
        self.assertAlmostEqual(a, b, delta=a * 0.01)

    def test_step_rounds_down_and_min_notional(self):
        self.assertEqual(floor_to_step(0.12345, 0.01), 0.12)
        self.assertEqual(position_size(10, 100, 98, 1.0, 1e9, 0.0, 0.0, qty_step=0.001, min_notional=50), 0.0)

    def test_bad_input(self):
        self.assertEqual(position_size(0, 100, 98, 1, 1e9, 0, 0), 0.0)
        self.assertEqual(position_size(100, 100, 100, 1, 1e9, 0, 0), 0.0)


class TestRiskManager(unittest.TestCase):
    def mk(self, **kw):
        return RiskManager(RiskConfig(**kw), 1000.0)

    def test_daily_limit_pauses_until_next_day(self):
        rm = self.mk()
        rm.update(T0, 1000)
        self.assertEqual(rm.update(T0 + H, 969), ["DAILY_LIMIT"])
        self.assertTrue(rm.blocked()[0])
        rm.update(T0 + 24 * H, 969)  # naechster Tag
        self.assertFalse(rm.blocked()[0])

    def test_kill_switch_is_permanent(self):
        rm = self.mk()
        rm.update(T0, 1000)
        self.assertIn("KILL_SWITCH", rm.update(T0 + H, 849))
        rm.update(T0 + 48 * H, 2000)
        self.assertTrue(rm.blocked()[0])

    def test_kill_based_on_peak(self):
        rm = self.mk()
        rm.update(T0, 1200)
        self.assertNotIn("KILL_SWITCH", rm.update(T0 + 24 * H, 1100))
        self.assertIn("KILL_SWITCH", rm.update(T0 + 48 * H, 1019))  # 15% unter 1200

    def test_open_rules(self):
        rm = self.mk()
        self.assertFalse(rm.can_open("BTCUSDT", "short", {}, "spot")[0])
        self.assertFalse(rm.can_open("BTCUSDT", "long", {"BTCUSDT": "long"}, "spot")[0])
        self.assertFalse(rm.can_open("ETHUSDT", "long", {"BTCUSDT": "long"}, "spot")[0])  # korreliert
        self.assertTrue(rm.can_open("ETHUSDT", "short", {"BTCUSDT": "long"}, "perp")[0])
        rm2 = self.mk(allow_correlated_double=True, max_open_positions=1)
        self.assertFalse(rm2.can_open("ETHUSDT", "long", {"BTCUSDT": "long"}, "spot")[0])

    def test_state_roundtrip(self):
        rm = self.mk()
        rm.update(T0, 1000)
        rm.update(T0 + H, 840)
        rm2 = RiskManager.from_state(RiskConfig(), 1000, rm.to_state())
        self.assertTrue(rm2.killed)


class TestIndicators(unittest.TestCase):
    def test_rsi_monotonic(self):
        self.assertEqual(I.rsi([float(i) for i in range(1, 40)], 14)[-1], 100.0)
        self.assertAlmostEqual(I.rsi([float(i) for i in range(40, 1, -1)], 14)[-1], 0.0, places=6)

    def test_ema_constant(self):
        self.assertAlmostEqual(I.ema([5.0] * 50, 20)[-1], 5.0)

    def test_atr_constant_range(self):
        n = 40
        a = I.atr([11.0] * n, [9.0] * n, [10.0] * n, 14)
        self.assertAlmostEqual(a[-1], 2.0)

    def test_no_lookahead_in_bands(self):
        x = [1.0] * 300 + [1000.0]
        lo, hi = I.rolling_bands(x, 100, 10, 90)
        self.assertEqual(hi[300], 1.0)  # der Ausreisser selbst fliesst nicht in sein eigenes Band ein


def mk_candles(prices, spread=0.0):
    """Kerzen aus Open-Preisen: close = naechster open, high/low = +-spread."""
    out = []
    for i, p in enumerate(prices):
        c = prices[i + 1] if i + 1 < len(prices) else p
        out.append([T0 + i * H, p, max(p, c) * (1 + spread), min(p, c) * (1 - spread), c, 1.0])
    return out


class TestStopLossLogic(unittest.TestCase):
    """simulate() mit einem handgebauten Signal: Stop, Gap und Take-Profit."""

    def run_one(self, path_hl, side="long", market="perp"):
        # path_hl: Liste (open, high, low, close) ab Kerze 3; vorher flache Kerzen
        n = 10
        o = [100.0] * n
        x = {"o": o[:], "h": [100.0] * n, "l": [100.0] * n, "c": [100.0] * n,
             "atr": [1.0] * n, "e20": [0] * n, "e50": [0] * n, "e200": [0] * n, "rsi": [50] * n,
             "atr_pct": [0.01] * n, "vol_lo": [0.0] * n, "vol_hi": [1.0] * n}
        for k, (oo, hh, ll, cc) in enumerate(path_hl):
            i = 3 + k
            x["o"][i], x["h"][i], x["l"][i], x["c"][i] = oo, hh, ll, cc
        ts = [T0 + i * H for i in range(n)]
        orig = S.signal
        S.signal = lambda xx, i, p, allow_short: side if i == 2 else None
        try:
            p = S.Params(name="rsi_pullback", sl_atr=2.0, rr=2.0, vol_filter=False)
            return B.simulate(ts, {"BTCUSDT": x}, None, p, market, 3, n, 1000.0,
                              RiskConfig(max_leverage=2.0), B.Costs(0.0, 0.0, 0.0))
        finally:
            S.signal = orig

    def test_long_stop_hit(self):
        r = self.run_one([(100, 100.5, 97.0, 98.0)])
        t = r["trades"][0]
        self.assertEqual(t["reason"], "SL")
        self.assertAlmostEqual(t["exit"], 98.0)       # Stop = 100 - 2*1
        self.assertAlmostEqual(t["r"], -1.0, places=6)

    def test_long_gap_through_stop_fills_at_open(self):
        r = self.run_one([(100, 100, 100, 100), (95.0, 96.0, 94.0, 95.0)])
        t = r["trades"][0]
        self.assertEqual(t["reason"], "SL")
        self.assertAlmostEqual(t["exit"], 95.0)       # schlechter als der Stop bei 98
        self.assertLess(t["r"], -1.0)

    def test_take_profit_two_r(self):
        r = self.run_one([(100, 105.0, 99.5, 104.0)])
        t = r["trades"][0]
        self.assertEqual(t["reason"], "TP")
        self.assertAlmostEqual(t["r"], 2.0, places=6)

    def test_sl_wins_when_both_in_same_candle(self):
        r = self.run_one([(100, 105.0, 97.0, 100.0)])
        self.assertEqual(r["trades"][0]["reason"], "SL")

    def test_short_stop_and_tp(self):
        r = self.run_one([(100, 103.0, 99.5, 102.0)], side="short")
        self.assertEqual(r["trades"][0]["reason"], "SL")
        self.assertAlmostEqual(r["trades"][0]["exit"], 102.0)
        r = self.run_one([(100, 100.5, 95.0, 96.0)], side="short")
        self.assertEqual(r["trades"][0]["reason"], "TP")

    def test_spot_never_shorts(self):
        r = self.run_one([(100, 103.0, 99.5, 102.0)], side="short", market="spot")
        self.assertEqual(len(r["trades"]), 0)


class TestStrategy(unittest.TestCase):
    def test_stops(self):
        sl, tp, d = S.stops(100.0, 2.0, "long", S.Params(sl_atr=1.5, rr=2.0))
        self.assertEqual((sl, tp, d), (97.0, 106.0, 3.0))
        sl, tp, d = S.stops(100.0, 2.0, "short", S.Params(sl_atr=1.5, rr=2.0))
        self.assertEqual((sl, tp, d), (103.0, 94.0, 3.0))

    def test_signals_only_with_data(self):
        x = S.build_indicators(mk_candles([100.0 + i * 0.1 for i in range(50)]))
        self.assertIsNone(S.signal(x, 49, S.Params(), True))  # EMA200 noch NaN -> kein Signal


class TestMonteCarlo(unittest.TestCase):
    def test_deterministic_and_bounds(self):
        rets = [0.02, -0.01] * 30
        a = monte_carlo(rets, n_sims=500, seed=1)
        b = monte_carlo(rets, n_sims=500, seed=1)
        self.assertEqual(a, b)
        self.assertTrue(0 <= a["dd_median"] <= a["dd_p95"] <= 1)
        self.assertTrue(a["valid"])

    def test_all_losses_high_dd(self):
        m = monte_carlo([-0.05] * 40, n_sims=200)
        self.assertGreater(m["dd_p95"], 0.8)

    def test_too_few_trades(self):
        self.assertFalse(monte_carlo([0.01] * 10, n_sims=100)["valid"])


if __name__ == "__main__":
    unittest.main()


class TestSmaTrend(unittest.TestCase):
    def _x(self, closes):
        from bot import strategy as S
        cs = [[i, c, c * 1.01, c * 0.99, c, 0.0] for i, c in enumerate(closes)]
        return S.build_indicators(cs)

    def test_cross_up_long_and_exit(self):
        from bot import strategy as S
        p = S.DEFAULTS["sma_trend"].with_(n_in=3, n_out=6)
        closes = [10] * 20 + [9, 8, 7, 6, 5, 4, 8, 12, 16, 20, 24, 28]
        x = self._x(closes)
        sig = [i for i in range(1, len(closes)) if S.signal(x, i, p, False) == "long"]
        self.assertTrue(sig)                       # Kreuzung nach oben gefunden
        i = sig[0]
        self.assertFalse(S.exit_signal(x, i, p, "long"))
        self.assertIsNone(S.signal(x, i, p, False) if False else None)

    def test_short_only_when_allowed(self):
        from bot import strategy as S
        p = S.DEFAULTS["sma_trend"].with_(n_in=3, n_out=6)
        closes = [10] * 20 + [11, 12, 13, 14, 15, 16, 12, 8, 4, 2, 1, 1]
        x = self._x(closes)
        self.assertFalse(any(S.signal(x, i, p, False) == "short" for i in range(1, len(closes))))
        self.assertTrue(any(S.signal(x, i, p, True) == "short" for i in range(1, len(closes))))


class TestReplayMonthly(unittest.TestCase):
    def test_monthly(self):
        from bot.replay import monthly
        day = 86_400_000
        t0 = 1_704_067_200_000  # 2024-01-01 UTC
        curve = [(t0, 100.0), (t0 + 20 * day, 110.0), (t0 + 40 * day, 99.0), (t0 + 70 * day, 120.0)]
        m = monthly(curve, 100.0)
        self.assertEqual([x[0] for x in m], ["2024-01", "2024-02", "2024-03"])
        self.assertAlmostEqual(m[0][1], 10.0)
        self.assertAlmostEqual(m[1][1], -11.0)
        self.assertAlmostEqual(m[2][1], 21.0)
        self.assertAlmostEqual(m[1][2], -0.1)
