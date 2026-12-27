"""SQLite: Trades, Entscheidungen, Positionen, Equity-Verlauf und Bot-Zustand (kv)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS positions (
  symbol TEXT PRIMARY KEY, side TEXT, qty REAL, entry REAL, sl REAL, tp REAL, risk_amt REAL,
  fee_entry REAL, entry_ts INTEGER, mode TEXT, eq_at_entry REAL);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, side TEXT, qty REAL, entry REAL, exit REAL,
  entry_ts INTEGER, exit_ts INTEGER, pnl REAL, r REAL, reason TEXT, mode TEXT);
CREATE TABLE IF NOT EXISTS equity (ts INTEGER, equity REAL);
CREATE TABLE IF NOT EXISTS decisions (ts INTEGER, symbol TEXT, event TEXT, detail TEXT);
"""


class DB:
    def __init__(self, path: str):
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=15)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")      # robust gegen Stromausfall mitten im Schreiben
        self.conn.execute("PRAGMA synchronous=FULL")
        self.lock = threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def _exec(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    # --- kv ---
    def kv_get(self, key: str, default=None):
        rows = self._all("SELECT v FROM kv WHERE k=?", (key,))
        return json.loads(rows[0]["v"]) if rows else default

    def kv_set(self, key: str, value) -> None:
        self._exec("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                   (key, json.dumps(value)))

    # --- Entscheidungen / Equity ---
    def log(self, event: str, symbol: str = "", detail: str = "") -> None:
        self._exec("INSERT INTO decisions(ts,symbol,event,detail) VALUES(?,?,?,?)",
                   (int(time.time() * 1000), symbol, event, detail))

    def decisions(self, limit: int = 100) -> list:
        return self._all("SELECT * FROM decisions ORDER BY ts DESC LIMIT ?", (limit,))

    def add_equity(self, ts: int, equity: float) -> None:
        self._exec("INSERT INTO equity(ts,equity) VALUES(?,?)", (ts, equity))

    def equity_series(self, limit: int = 5000) -> list:
        rows = self._all("SELECT ts, equity FROM equity ORDER BY ts DESC LIMIT ?", (limit,))
        return list(reversed(rows))

    # --- Positionen ---
    def positions(self) -> dict:
        return {r["symbol"]: r for r in self._all("SELECT * FROM positions")}

    def upsert_position(self, p: dict) -> None:
        cols = ["symbol", "side", "qty", "entry", "sl", "tp", "risk_amt", "fee_entry", "entry_ts", "mode",
                "eq_at_entry"]
        self._exec(f"INSERT OR REPLACE INTO positions({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                   tuple(p.get(c) for c in cols))

    def update_stop(self, symbol: str, sl: float) -> None:
        self._exec("UPDATE positions SET sl=? WHERE symbol=?", (sl, symbol))

    def delete_position(self, symbol: str) -> None:
        self._exec("DELETE FROM positions WHERE symbol=?", (symbol,))

    # --- Trades ---
    def add_trade(self, t: dict) -> None:
        cols = ["symbol", "side", "qty", "entry", "exit", "entry_ts", "exit_ts", "pnl", "r", "reason", "mode"]
        self._exec(f"INSERT INTO trades({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                   tuple(t.get(c) for c in cols))

    def trades(self, limit: int = 200) -> list:
        return self._all("SELECT * FROM trades ORDER BY id DESC LIMIT ?", (limit,))
