"""Ausfuehrung: Datenfeed, Paper-Executor (Simulation) und Bybit-Executor (ccxt, Spot).

WICHTIG: Der ExchangeExecutor ist gegen die ccxt-API geprueft, aber NICHT gegen Bybit getestet.
Genau dafuer gibt es die Testnet-Phase. Jede Order bekommt direkt nach dem Einstieg einen echten
Stop-Loss bei der Boerse; laesst der sich nicht bestaetigen, wird die Position sofort wieder verkauft.
"""
from __future__ import annotations

import logging
import os
import time

from . import data as D
from .risk import floor_to_step

log = logging.getLogger("bot")


class Feed:
    """Oeffentliche Bybit-Marktdaten (Mainnet, kein Key noetig)."""

    def __init__(self, interval: str = "240"):
        self.interval = interval
        self.step = D.INTERVAL_MS[interval]

    def closed_candles(self, symbol: str, n: int = 300) -> list:
        res = D._get("/v5/market/kline", {"category": "spot", "symbol": symbol, "interval": self.interval,
                                          "limit": min(n + 1, 1000)})
        rows = sorted(D._parse(res.get("list", [])), key=lambda c: c[0])
        now = int(time.time() * 1000)
        return [c for c in rows if c[0] + self.step <= now][-n:]   # nur geschlossene Kerzen

    def quote(self, symbol: str):
        res = D._get("/v5/market/tickers", {"category": "spot", "symbol": symbol})
        t = res["list"][0]
        return float(t["bid1Price"]), float(t["ask1Price"])


class PaperExecutor:
    """Simuliert Spot-Fuellungen mit Live-Preisen, Gebuehr und Slippage. Kein Geld, keine Boerse."""
    mode = "paper"

    def __init__(self, db, feed: Feed, capital: float, fee: float, slip: float):
        self.db, self.feed, self.fee, self.slip = db, feed, fee, slip
        if self.db.kv_get("paper_cash") is None:
            self.db.kv_set("paper_cash", capital)

    @property
    def cash(self) -> float:
        return float(self.db.kv_get("paper_cash"))

    def quote(self, symbol):
        return self.feed.quote(symbol)

    def equity(self, prices: dict) -> float:
        return self.cash + sum(p["qty"] * prices.get(s, p["entry"]) for s, p in self.db.positions().items())

    def open_long(self, symbol, qty, ref_ask, sl):
        fill = ref_ask * (1 + self.slip)
        fee = fill * qty * self.fee
        self.db.kv_set("paper_cash", self.cash - fill * qty - fee)
        return {"fill": fill, "fee": fee, "qty": qty}

    def close_long(self, symbol, qty, ref_bid, reason):
        fill = ref_bid * (1 - self.slip)
        fee = fill * qty * self.fee
        self.db.kv_set("paper_cash", self.cash + fill * qty - fee)
        return {"fill": fill, "fee": fee}

    def set_stop(self, symbol, qty, sl):
        pass  # der Stop liegt nur in der DB; geprueft wird gegen jede geschlossene Kerze

    def stop_exit(self, symbol, pos, candle):
        """Wurde der Stop in der soeben geschlossenen Kerze ausgeloest? -> Fuellpreis oder None."""
        if candle[0] < pos["entry_ts"]:
            return None                         # Kerze begann vor dem Einstieg
        o, l = candle[1], candle[3]
        if o <= pos["sl"]:
            px = o * (1 - self.slip)           # Gap: Fuellung zum Open, schlechter als der Stop
        elif l <= pos["sl"]:
            px = pos["sl"] * (1 - self.slip)
        else:
            return None
        fee = px * pos["qty"] * self.fee
        self.db.kv_set("paper_cash", self.cash + px * pos["qty"] - fee)
        return {"fill": px, "fee": fee}

    def reconcile(self):
        return []


class ExchangeExecutor:
    """Bybit Spot ueber ccxt. mode = 'testnet' oder 'live'."""

    def __init__(self, db, testnet: bool, fee: float):
        import ccxt  # erst hier importieren: Paper-Modus und Tests brauchen ccxt nicht
        self.db, self.fee = db, fee
        self.mode = "testnet" if testnet else "live"
        pre = "BYBIT_TESTNET_" if testnet else "BYBIT_"
        key, secret = os.getenv(pre + "API_KEY"), os.getenv(pre + "API_SECRET")
        if not key or not secret:
            raise RuntimeError(f"{pre}API_KEY / {pre}API_SECRET fehlen in .env")
        self.ex = ccxt.bybit({"apiKey": key, "secret": secret, "enableRateLimit": True,
                              "options": {"defaultType": "spot"}})
        if testnet:
            self.ex.set_sandbox_mode(True)
        self.ex.load_markets()

    @staticmethod
    def _s(symbol: str) -> str:
        return symbol[:-4] + "/USDT"

    def quote(self, symbol):
        t = self.ex.fetch_ticker(self._s(symbol))
        return float(t["bid"]), float(t["ask"])

    def _free(self, base: str) -> float:
        return float(self.ex.fetch_balance().get("free", {}).get(base, 0.0) or 0.0)

    def equity(self, prices: dict) -> float:
        bal = self.ex.fetch_balance().get("total", {})
        eq = float(bal.get("USDT", 0.0) or 0.0)
        for sym, px in prices.items():
            eq += float(bal.get(sym[:-4], 0.0) or 0.0) * px
        return eq

    # --- Stop-Loss als echte Order bei der Boerse ---
    def _cancel_stops(self, symbol):
        s = self._s(symbol)
        try:
            for o in self.ex.fetch_open_orders(s, None, None, {"trigger": True}):
                self.ex.cancel_order(o["id"], s, {"trigger": True})
        except Exception as e:
            log.warning("Stop-Orders abbrechen fehlgeschlagen (%s): %s", symbol, e)

    def _place_stop(self, symbol, qty, sl):
        s = self._s(symbol)
        base = symbol[:-4]
        qty = min(qty, self._free(base))
        qty = float(self.ex.amount_to_precision(s, qty))
        trig = float(self.ex.price_to_precision(s, sl))
        o = self.ex.create_order(s, "market", "sell", qty, None, {"triggerPrice": trig})
        open_ids = [x["id"] for x in self.ex.fetch_open_orders(s, None, None, {"trigger": True})]
        if o["id"] not in open_ids:
            raise RuntimeError("Stop-Loss bei Bybit nicht bestaetigt")
        self.db.kv_set(f"stop_order_{symbol}", o["id"])
        return o["id"]

    def open_long(self, symbol, qty, ref_ask, sl):
        s = self._s(symbol)
        qty = float(self.ex.amount_to_precision(s, qty))
        o = self.ex.create_order(s, "market", "buy", qty, ref_ask)   # price -> ccxt rechnet Menge korrekt
        o = self.ex.fetch_order(o["id"], s)
        filled = float(o.get("filled") or 0.0)
        if filled <= 0:
            raise RuntimeError(f"Kauf nicht gefuellt: {o.get('status')}")
        avg = float(o.get("average") or ref_ask)
        fee = filled * avg * self.fee
        try:
            self._place_stop(symbol, filled, sl)
        except Exception as e:
            log.error("Stop-Loss konnte nicht gesetzt werden -> Position sofort schliessen: %s", e)
            self._market_sell_all(symbol)
            raise RuntimeError(f"Stop-Loss nicht bestaetigt, Position wieder verkauft: {e}")
        return {"fill": avg, "fee": fee, "qty": min(filled, self._free(symbol[:-4]) or filled)}

    def _market_sell_all(self, symbol):
        s = self._s(symbol)
        self._cancel_stops(symbol)
        qty = float(self.ex.amount_to_precision(s, self._free(symbol[:-4])))
        if qty <= 0:
            return None
        o = self.ex.create_order(s, "market", "sell", qty)
        return self.ex.fetch_order(o["id"], s)

    def close_long(self, symbol, qty, ref_bid, reason):
        o = self._market_sell_all(symbol)
        avg = float(o.get("average") or ref_bid) if o else ref_bid
        return {"fill": avg, "fee": avg * qty * self.fee}

    def set_stop(self, symbol, qty, sl):
        """Stop nachziehen: alten abbrechen, neuen setzen. Misslingt das, ist die Position ungeschuetzt
        -> sofort schliessen."""
        self._cancel_stops(symbol)
        try:
            self._place_stop(symbol, qty, sl)
        except Exception:
            self._market_sell_all(symbol)
            raise

    def stop_exit(self, symbol, pos, candle):
        """Hat Bybit den Stop ausgefuehrt? (Coin-Bestand weg und Stop-Order geschlossen)"""
        if self._free(symbol[:-4]) >= pos["qty"] * 0.5:
            return None
        oid = self.db.kv_get(f"stop_order_{symbol}")
        px = None
        try:
            if oid:
                o = self.ex.fetch_order(oid, self._s(symbol), {"trigger": True})
                px = float(o.get("average") or 0) or None
        except Exception as e:
            log.warning("Stop-Order nicht abrufbar: %s", e)
        px = px or float(candle[3])
        return {"fill": px, "fee": px * pos["qty"] * self.fee}

    def reconcile(self) -> list:
        """Beim Start: DB-Positionen mit dem echten Bestand vergleichen. Gibt Warnungen zurueck."""
        warns = []
        for sym, pos in self.db.positions().items():
            free = self._free(sym[:-4])
            if free < pos["qty"] * 0.5:
                warns.append(f"{sym}: DB sagt Position offen, Bestand bei Bybit fehlt ({free}) -> als geschlossen markieren")
        return warns
