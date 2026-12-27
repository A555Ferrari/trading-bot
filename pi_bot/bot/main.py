"""Bot-Hauptschleife.

Ablauf pro Durchgang (alle poll_seconds): fuer jedes Symbol die zuletzt GESCHLOSSENE Kerze holen; ist sie neu,
Positionen verwalten (Stop nachziehen / Ausstieg) bzw. Einstieg pruefen. Danach Konto bewerten und die
Risiko-Limits (Tages-Verlust, Max-Drawdown/Kill-Switch) pruefen.

Start:  python -m bot.main            (MODE aus config.yaml, Standard paper)
        python -m bot.main --once     (ein Durchgang, zum Testen)
        python -m bot.main --reset-kill   (Kill-Switch nach manueller Pruefung zuruecksetzen)
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import signal
import sys
import time
from logging.handlers import RotatingFileHandler

import yaml

from . import notify
from . import strategy as S
from .db import DB
from .execution import ExchangeExecutor, Feed, PaperExecutor
from .risk import RiskConfig, RiskManager, floor_to_step, position_size

log = logging.getLogger("bot")


def load_config(path: str = "config.yaml") -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def setup_logging(path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("bot")
    root.setLevel(logging.INFO)
    for h in (RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3), logging.StreamHandler()):
        h.setFormatter(fmt)
        root.addHandler(h)


def build_params(cfg: dict) -> S.Params:
    name = cfg["strategy"]
    return S.DEFAULTS[name].with_(**(cfg.get("params", {}).get(name) or {}))


def risk_config(cfg: dict) -> RiskConfig:
    r = cfg.get("risk", {})
    return RiskConfig(risk_per_trade_pct=r.get("risk_per_trade_pct", 1.0),
                      max_open_positions=r.get("max_open_positions", 2),
                      allow_correlated_double=r.get("allow_correlated_double", False),
                      daily_loss_limit_pct=r.get("daily_loss_limit_pct", 3.0),
                      max_drawdown_pct=r.get("max_drawdown_pct", 15.0),
                      max_leverage=1.0, max_spread_pct=r.get("max_spread_pct", 0.10))


def check_gate(cfg: dict, path: str = "reports/results.json"):
    """Testnet/Live nur, wenn der Backtest fuer genau diese Strategie das Gate bestanden hat."""
    try:
        with open(path) as f:
            results = json.load(f)
    except Exception:
        return False, f"{path} fehlt - zuerst Backtest laufen lassen (python -m bot.backtest --fixed ...)"
    for r in results:
        if r.get("strategy") == cfg["strategy"] and r.get("market") == cfg.get("market", "spot") \
                and str(r.get("interval", "60")) == str(cfg.get("interval", "240")):
            return (str(r.get("gate", "")).startswith("GO"), r.get("gate", "?"))
    return False, "keine Backtest-Ergebnisse fuer diese Kombination (Strategie/Markt/Intervall)"


ALLOWED_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")


class Bot:
    def __init__(self, cfg: dict, db: DB, feed: Feed, ex, notify_fn=notify.send, journal: str | None = None):
        allowed = set(cfg.get("allowed_symbols") or ALLOWED_SYMBOLS)
        bad = [x for x in cfg["symbols"] if x not in allowed]
        if bad:   # Schutz vor Rug-Pull-/Scam-Coins: nur gelistete Grosswerte
            raise ValueError(f"Symbol(e) nicht in der Whitelist: {bad}. Erlaubt: {sorted(allowed)}")
        self.cfg, self.db, self.feed, self.ex, self.notify = cfg, db, feed, ex, notify_fn
        self.p = build_params(cfg)
        if self.p.name == "dip_buy" and ex.mode != "paper":
            raise ValueError("dip_buy ist nur als Paper-Bot freigegeben (kein Stop-Loss, nur Backtest-Evidenz)")
        self.symbols = cfg.get("symbols", ["BTCUSDT", "ETHUSDT"])
        self.rc = risk_config(cfg)
        self.step = feed.step
        co = cfg.get("costs", {})
        self.fee, self.slip = co.get("taker_fee_spot", 0.001), co.get("slippage", 0.0002)
        self.limits = cfg.get("exchange_limits", {})
        self.journal = journal or cfg.get("paths", {}).get("journal_csv", "data/trade_journal.csv")
        self.last_close: dict = {}
        self._last_err_notify = 0.0
        start_eq = float(cfg.get("capital_usdt", 55.0)) if ex.mode == "paper" else ex.equity({})
        st = db.kv_get("risk_state")
        self.rm = RiskManager.from_state(self.rc, start_eq, st) if st else RiskManager(self.rc, start_eq)

    # ---------------- Hilfen ----------------
    def _now_ms(self) -> int:
        return int(time.time() * 1000)

    def _prices(self) -> dict:
        px = dict(self.last_close)
        for sym in self.db.positions():
            try:
                px[sym] = self.ex.quote(sym)[0]
            except Exception:
                pass
        return px

    def _equity(self) -> float:
        return self.ex.equity(self._prices())

    def _alert_error(self, text: str) -> None:
        log.error(text)
        if time.time() - self._last_err_notify > 3600:      # nicht mehr als 1 Fehlermeldung pro Stunde
            self._last_err_notify = time.time()
            self.notify(f"FEHLER: {text}")

    def _persist_risk(self) -> None:
        self.db.kv_set("risk_state", self.rm.to_state())

    # ---------------- Hauptschritt ----------------
    def tick(self) -> str:
        db = self.db
        if db.kv_get("manual_stop"):
            if db.positions():
                self._flatten("MANUAL")
            db.kv_set("status", "stopped (manuell)")
            return "stopped"
        if self.rm.killed:
            db.kv_set("status", "KILL-SWITCH")
            return "killed"

        for sym in self.symbols:
            try:
                self._process(sym)
            except Exception as e:
                db.log("ERROR", sym, str(e))
                self._alert_error(f"{sym}: {e}")

        try:
            eq = self._equity()
        except Exception as e:
            self._alert_error(f"Konto-Stand nicht lesbar: {e}")
            return "error"
        now = self._now_ms()
        db.add_equity(now, eq)
        events = self.rm.update(now, eq)
        self._persist_risk()
        if "DAILY_LIMIT" in events:
            db.log("DAILY_LIMIT", "", f"equity={eq:.2f}")
            self.notify(f"Tages-Verlustlimit ({self.rc.daily_loss_limit_pct}%) erreicht. Keine neuen Trades bis morgen (UTC). Equity {eq:.2f} USDT")
        if "KILL_SWITCH" in events:
            db.log("KILL_SWITCH", "", f"equity={eq:.2f}")
            self._flatten("KILL")
            self.notify(f"KILL-SWITCH: Max-Drawdown {self.rc.max_drawdown_pct}% erreicht. Alle Positionen geschlossen, Bot gestoppt. Equity {eq:.2f} USDT")
            db.kv_set("status", "KILL-SWITCH")
            return "killed"
        blocked, why = self.rm.blocked()
        db.kv_set("status", f"pausiert ({why})" if blocked else "laeuft")
        db.kv_set("heartbeat", now)
        db.kv_set("mode", self.ex.mode)
        notify.ping()                                  # externer Totmann-Alarm (optional, HEARTBEAT_URL)
        return "ok"

    MAX_CATCHUP = 60      # max. verpasste Kerzen, die nach einem Ausfall nachgeholt werden (60 x 4h = 10 Tage)

    def _process(self, sym: str) -> None:
        candles = self.feed.closed_candles(sym, 300)
        if len(candles) < max(self.p.n_in, self.p.n_out) + 20:
            self.db.log("NO_DATA", sym, f"nur {len(candles)} Kerzen")
            return
        last = candles[-1]
        if self._now_ms() - (last[0] + self.step) > 2 * self.step:
            self.db.log("STALE_DATA", sym, "letzte Kerze zu alt - kein Trading")
            return
        self.last_close[sym] = last[4]
        last_ts = self.db.kv_get(f"last_ts_{sym}")
        if last_ts == last[0]:
            return                                    # diese Kerze ist schon verarbeitet
        x = S.build_indicators(candles)
        n = len(candles)
        if last_ts is None:
            pending = [n - 1]                         # erster Start: nur die aktuelle Kerze, keine Historie
        else:
            pending = [k for k in range(n) if candles[k][0] > last_ts][-self.MAX_CATCHUP:]
        for k in pending:
            cand = candles[k]
            pos = self.db.positions().get(sym)
            if pos:
                self._manage(sym, pos, x, k, cand)    # Stops/Ausstiege auch fuer verpasste Kerzen pruefen
            elif k == n - 1:
                self._enter(sym, x, k, cand)          # neue Einstiege nur auf der aktuellen Kerze (nie auf alten Signalen)
            self.db.kv_set(f"last_ts_{sym}", cand[0])
        if len(pending) > 1:
            self.db.log("CATCHUP", sym, f"{len(pending)} verpasste Kerzen nachgeholt")
            self.notify(f"{sym}: {len(pending)} verpasste Kerzen nach Ausfall nachgeholt (Stops/Ausstiege geprueft).")

    # ---------------- Position verwalten ----------------
    def _manage(self, sym, pos, x, i, last) -> None:
        hit = self.ex.stop_exit(sym, pos, last)
        if hit:
            self._record_close(sym, pos, hit["fill"], hit["fee"], "SL", last[0] + self.step)
            return
        tp_px = S.take_profit(self.p, pos["entry"], last, pos["entry_ts"])
        if tp_px is not None:
            res = self.ex.close_long(sym, pos["qty"], tp_px, "TP")
            self._record_close(sym, pos, res["fill"], res["fee"], "TP", last[0] + self.step)
            return
        if S.time_exit(self.p, pos["entry_ts"], last[0], self.step):
            bid, _ = self.ex.quote(sym)
            res = self.ex.close_long(sym, pos["qty"], bid, "TIME")
            self._record_close(sym, pos, res["fill"], res["fee"], "TIME", last[0] + self.step)
            return
        if S.exit_signal(x, i, self.p, "long"):
            bid, _ = self.ex.quote(sym)
            res = self.ex.close_long(sym, pos["qty"], bid, "CROSS")
            self._record_close(sym, pos, res["fill"], res["fee"], "EXIT_SIGNAL", last[0] + self.step)
            return
        if self.p.trail:
            new_sl = max(pos["sl"], last[4] - self.p.sl_atr * x["atr"][i])
            if new_sl > pos["sl"] * (1 + 1e-9):
                self.ex.set_stop(sym, pos["qty"], new_sl)
                self.db.update_stop(sym, new_sl)
                self.db.log("TRAIL", sym, f"sl {pos['sl']:.4f} -> {new_sl:.4f}")

    def _record_close(self, sym, pos, fill, fee, reason, ts) -> None:
        pnl = (fill - pos["entry"]) * pos["qty"] - pos["fee_entry"] - fee
        r = pnl / pos["risk_amt"] if pos["risk_amt"] else 0.0
        t = {"symbol": sym, "side": pos["side"], "qty": pos["qty"], "entry": pos["entry"], "exit": fill,
             "entry_ts": pos["entry_ts"], "exit_ts": ts, "pnl": pnl, "r": r, "reason": reason, "mode": self.ex.mode}
        self.db.add_trade(t)
        self.db.delete_position(sym)
        self.db.log("CLOSE", sym, f"{reason} pnl={pnl:.3f} r={r:.2f}")
        self._journal(t)
        self.notify(f"[{self.ex.mode}] {sym} geschlossen ({reason}): {pnl:+.3f} USDT ({r:+.2f}R)")

    def _journal(self, t: dict) -> None:
        new = not os.path.exists(self.journal)
        os.makedirs(os.path.dirname(self.journal) or ".", exist_ok=True)
        with open(self.journal, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(t))
            if new:
                w.writeheader()
            w.writerow(t)

    def _flatten(self, reason: str) -> None:
        for sym, pos in list(self.db.positions().items()):
            try:
                bid, _ = self.ex.quote(sym)
                res = self.ex.close_long(sym, pos["qty"], bid, reason)
                self._record_close(sym, pos, res["fill"], res["fee"], reason, self._now_ms())
            except Exception as e:
                self._alert_error(f"Schliessen von {sym} fehlgeschlagen ({reason}): {e} - BITTE MANUELL PRUEFEN")

    # ---------------- Einstieg ----------------
    def _enter(self, sym, x, i, last) -> None:
        blocked, why = self.rm.blocked()
        if blocked:
            return
        if not S.signal(x, i, self.p, False):
            return
        open_sides = {s: "long" for s in self.db.positions()}
        ok, why = self.rm.can_open(sym, "long", open_sides, "spot")
        if not ok:
            self.db.log("SKIP", sym, why)
            return
        bid, ask = self.ex.quote(sym)
        spread = (ask - bid) / ((ask + bid) / 2) * 100
        if spread > self.rc.max_spread_pct:
            self.db.log("SKIP", sym, f"spread {spread:.3f}% zu gross")
            return
        if abs(ask / last[4] - 1) > 0.03:
            self.db.log("SKIP", sym, f"preis {ask} weicht >3% von der Kerze {last[4]} ab")
            return
        eq = self._equity()
        lim = self.limits.get(sym, {})
        if self.p.name == "dip_buy":
            # Kein Stop: gleich grosse Position pro Coin (Konto / max. Positionen), nie mehr als das Bargeld.
            sl, dist = 0.0, ask
            notional = self.rm.max_notional_per_position(eq)
            cash = getattr(self.ex, "cash", None)
            if cash is not None:
                notional = min(notional, cash)
            qty = floor_to_step(notional / (ask * (1 + self.slip) * (1 + self.fee)), lim.get("qty_step"))
            if qty * ask < lim.get("min_notional", 0.0):
                qty = 0.0
        else:
            sl, _, dist = S.stops(ask, x["atr"][i], "long", self.p)
            qty = position_size(eq, ask, sl, self.rc.risk_per_trade_pct, self.rm.max_notional_per_position(eq),
                                self.fee, self.slip, lim.get("qty_step"), lim.get("min_notional", 0.0))
        if qty <= 0:
            self.db.log("SKIP", sym, "Positionsgroesse 0 (unter Mindestgroesse)")
            return
        res = self.ex.open_long(sym, qty, ask, sl)
        qty = res["qty"]
        self.db.upsert_position({"symbol": sym, "side": "long", "qty": qty, "entry": res["fill"], "sl": sl, "tp": None,
                                 "risk_amt": qty * dist, "fee_entry": res["fee"], "entry_ts": last[0] + self.step,
                                 "mode": self.ex.mode, "eq_at_entry": eq})
        self.db.log("OPEN", sym, f"qty={qty:.6f} fill={res['fill']:.4f} sl={sl:.4f}")
        if self.p.name == "dip_buy":
            tp = f" oder bei +{self.p.tp_pct:g} %" if self.p.tp_pct else ""
            self.notify(f"[{self.ex.mode}] {sym} DIP-KAUF {qty:.6f} @ {res['fill']:.4f}, Verkauf nach {self.p.hold_bars} Kerzen{tp}")
        else:
            self.notify(f"[{self.ex.mode}] {sym} LONG {qty:.6f} @ {res['fill']:.2f}, Stop {sl:.2f} (Risiko {self.rc.risk_per_trade_pct}%)")


def build_executor(cfg: dict, db: DB, feed: Feed):
    mode = os.getenv("MODE", cfg.get("mode", "paper")).lower()
    co = cfg.get("costs", {})
    if mode == "paper":
        return PaperExecutor(db, feed, float(cfg.get("capital_usdt", 55)), co.get("taker_fee_spot", 0.001),
                             co.get("slippage", 0.0002))
    if mode in ("testnet", "live"):
        ok, msg = check_gate(cfg)
        if not ok:
            raise SystemExit(f"{mode} gesperrt: Backtest-Gate nicht bestanden ({msg})")
        if mode == "live" and os.getenv("I_UNDERSTAND_LIVE") != "yes":
            raise SystemExit("live gesperrt: setze I_UNDERSTAND_LIVE=yes in .env, wenn du Testnet erfolgreich "
                             "durchlaufen hast und echtes Geld riskieren willst")
        return ExchangeExecutor(db, testnet=(mode == "testnet"), fee=co.get("taker_fee_spot", 0.001))
    raise SystemExit(f"Unbekannter MODE: {mode}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--reset-kill", action="store_true")
    a = ap.parse_args()
    cfg = load_config(a.config)
    setup_logging(cfg["paths"]["log"])
    db = DB(cfg["paths"]["db"])

    if a.reset_kill:
        st = db.kv_get("risk_state", {})
        st["killed"] = False
        st["peak_equity"] = 0.0
        db.kv_set("risk_state", st)
        db.kv_set("manual_stop", False)
        print("Kill-Switch und manueller Stopp zurueckgesetzt (Peak-Equity wird neu gesetzt).")
        return

    feed = Feed(str(cfg.get("interval", "240")))
    ex = build_executor(cfg, db, feed)
    bot = Bot(cfg, db, feed, ex)
    for w in ex.reconcile():
        bot._alert_error("Abgleich: " + w)
    bot.notify(f"Bot gestartet: mode={ex.mode} strategie={cfg['strategy']} symbole={bot.symbols}")

    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))
    poll = float(cfg.get("loop", {}).get("poll_seconds", 30))
    while not stop["flag"]:
        try:
            bot.tick()
        except Exception as e:  # nie abstuerzen: Fehler melden, weiterlaufen
            bot._alert_error(f"Unerwarteter Fehler: {e}")
        if a.once:
            break
        for _ in range(int(poll)):
            if stop["flag"]:
                break
            time.sleep(1)
    log.info("Bot beendet.")


if __name__ == "__main__":
    main()
