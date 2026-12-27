"""Auswertung der Paper-/Testnet-Phase: ist der Bot TECHNISCH bereit (Laufzeit, Fehler, Stops, Risiko)?
Gewinn/Verlust nach wenigen Wochen sagt nichts ueber die Strategie (zu wenige Trades) und ist kein Kriterium.

python -m bot.report --config variants/a.yaml [--days 30]"""
from __future__ import annotations

import argparse
import time

from .db import DB
from .main import load_config


def evaluate(db: DB, now_ms: int | None = None, bucket_min: int = 10) -> dict:
    now_ms = now_ms or int(time.time() * 1000)
    eq = db.equity_series(100000)
    dec = db.decisions(100000)
    trades = db.trades(10000)
    out = {"ticks": len(eq), "trades": len(trades)}
    if eq:
        t0, t1 = eq[0]["ts"], eq[-1]["ts"]
        b = bucket_min * 60_000
        have = {e["ts"] // b for e in eq}
        total = max(1, (t1 - t0) // b + 1)
        out.update(start=t0, end=t1, days=(t1 - t0) / 86_400_000, uptime=len(have) / total,
                   equity_start=eq[0]["equity"], equity_now=eq[-1]["equity"])
        peak, mdd = 0.0, 0.0
        for e in eq:
            peak = max(peak, e["equity"])
            if peak > 0:
                mdd = max(mdd, (peak - e["equity"]) / peak)
        out["max_dd"] = mdd
        gaps, last = [], eq[0]["ts"]
        for e in eq[1:]:
            if e["ts"] - last > 30 * 60_000:
                gaps.append((last, e["ts"] - last))
            last = e["ts"]
        out["gaps"] = gaps
    cnt = {}
    for d in dec:
        cnt[d["event"]] = cnt.get(d["event"], 0) + 1
    out["events"] = cnt
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [-t["pnl"] for t in trades if t["pnl"] <= 0]
    out["pf"] = (sum(wins) / sum(losses)) if losses and sum(losses) > 0 else None
    out["winrate"] = len(wins) / len(trades) if trades else None
    hb = db.kv_get("heartbeat")
    out["heartbeat_age_min"] = (now_ms - hb) / 60_000 if hb else None
    out["status"] = db.kv_get("status")
    out["open_positions"] = list(db.positions())
    out["checks"] = checks(out)
    return out


def checks(o: dict) -> list:
    """(Name, ok, Detail) - technische Kriterien fuer den Schritt Paper -> Testnet."""
    ev = o["events"]
    days = max(o.get("days", 0), 1e-9)
    res = [
        ("Laufzeit mindestens 14 Tage", o.get("days", 0) >= 14, f"{o.get('days', 0):.1f} Tage"),
        ("Verfuegbarkeit >= 95 %", o.get("uptime", 0) >= 0.95, f"{o.get('uptime', 0) * 100:.1f} %"),
        ("Herzschlag frisch (< 10 min)", o["heartbeat_age_min"] is not None and o["heartbeat_age_min"] < 10,
         "-" if o["heartbeat_age_min"] is None else f"{o['heartbeat_age_min']:.1f} min"),
        ("Fehler (ERROR) <= 3 pro Tag", ev.get("ERROR", 0) / days <= 3, f"{ev.get('ERROR', 0)} gesamt"),
        ("Kein Kill-Switch ausgeloest", ev.get("KILL_SWITCH", 0) == 0, f"{ev.get('KILL_SWITCH', 0)}x"),
        ("Drawdown < 15 %", o.get("max_dd", 0) < 0.15, f"{o.get('max_dd', 0) * 100:.1f} %"),
        ("Keine Luecken > 2 h", not any(g[1] > 2 * 3_600_000 for g in o.get("gaps", [])),
         f"{len(o.get('gaps', []))} Luecken > 30 min"),
    ]
    return res


def render(o: dict, name: str = "") -> str:
    L = [f"=== Paper-Auswertung {name} ==="]
    if "start" in o:
        L.append(f"Laufzeit: {o['days']:.1f} Tage, Verfuegbarkeit {o['uptime'] * 100:.1f} %, Status: {o['status']}")
        L.append(f"Equity: {o['equity_start']:.2f} -> {o['equity_now']:.2f} "
                 f"({(o['equity_now'] / o['equity_start'] - 1) * 100:+.2f} %), max. Drawdown {o['max_dd'] * 100:.1f} %")
    else:
        L.append("Noch keine Equity-Daten.")
    pf = "-" if o["pf"] is None else f"{o['pf']:.2f}"
    L.append(f"Trades: {o['trades']}  Offen: {', '.join(o['open_positions']) or '-'}  Profit Factor: {pf} "
             f"(bei < 20 Trades ohne Aussagekraft)")
    L.append("Ereignisse: " + (", ".join(f"{k}={v}" for k, v in sorted(o["events"].items())) or "-"))
    L.append("")
    for n, ok, d in o["checks"]:
        L.append(f"[{'OK' if ok else 'XX'}] {n}: {d}")
    allok = all(ok for _, ok, _ in o["checks"])
    L.append("")
    L.append("ERGEBNIS: technisch bereit fuer Testnet." if allok else
             "ERGEBNIS: noch NICHT bereit - die mit XX markierten Punkte klaeren.")
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    a = ap.parse_args()
    cfg = load_config(a.config)
    print(render(evaluate(DB(cfg["paths"]["db"])), a.config))


if __name__ == "__main__":
    main()
