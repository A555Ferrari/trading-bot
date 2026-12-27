"""Kurzzusammenfassung fuer Morgenwecker/Terminal: eine Zeile pro Bot, lokal, ohne Netzwerk.

python -m bot.summary --config variants/a.yaml --config variants/e.yaml [--json]
Liest nur die SQLite-Datenbank (read-only Auswertung), startet nichts und handelt nicht.
"""
from __future__ import annotations

import argparse
import json
import os
import time

from .db import DB
from .main import load_config


NAMES = {"a.yaml": "Strategie 1", "e.yaml": "Strategie 2"}


def summarize(db: DB, name: str, now_ms: int | None = None) -> dict:
    now_ms = now_ms or int(time.time() * 1000)
    eq = db.equity_series(100000)
    cur = eq[-1]["equity"] if eq else None
    start = eq[0]["equity"] if eq else None
    peak = max((x["equity"] for x in eq), default=0)
    day_ago = [x for x in eq if x["ts"] <= now_ms - 86_400_000]
    ref = day_ago[-1]["equity"] if day_ago else start
    hb = db.kv_get("heartbeat")
    age = round((now_ms - hb) / 60000) if hb else None
    status = db.kv_get("status", "noch nicht gestartet")
    return {
        "name": name, "status": status, "equity": cur,
        "total_pct": ((cur - start) / start * 100) if cur and start else 0.0,
        "day_pct": ((cur - ref) / ref * 100) if cur and ref else 0.0,
        "drawdown_pct": ((peak - cur) / peak * 100) if cur and peak else 0.0,
        "positions": sorted(db.positions().keys()), "heartbeat_min": age,
        "ok": str(status).startswith("laeuft") and age is not None and age <= 10,
    }


def sentence(s: dict) -> str:
    if s["equity"] is None:
        return f"{s['name']}: noch keine Daten."
    pos = (f"{len(s['positions'])} offen ({', '.join(p.replace('USDT', '') for p in s['positions'])})"
           if s["positions"] else "keine Position")
    warn = "" if s["ok"] else f" ACHTUNG: Status {s['status']}, Herzschlag vor {s['heartbeat_min']} min."
    return (f"{s['name']}: Konto {s['equity']:.2f} USDT, heute {s['day_pct']:+.1f} %, insgesamt {s['total_pct']:+.1f} %, "
            f"Drawdown {s['drawdown_pct']:.1f} %, {pos}.{warn}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", action="append", required=True)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    out = []
    for path in a.config:
        cfg = load_config(path)
        out.append(summarize(DB(cfg["paths"]["db"]), NAMES.get(os.path.basename(path), os.path.basename(path))))
    print(json.dumps(out, ensure_ascii=False) if a.json else "\n".join(sentence(s) for s in out))


if __name__ == "__main__":
    main()
