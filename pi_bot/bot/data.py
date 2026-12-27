"""Historische Daten von Bybit (V5, oeffentliche Endpunkte, kein API-Key noetig).

Nur Standardbibliothek. Kerzen kommen als Liste von [ts_ms, open, high, low, close, volume]
(aelteste zuerst). Unfertige Kerzen werden verworfen - Signale gibt es nur auf geschlossenen Kerzen.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://api.bybit.com"
INTERVAL_MS = {"1": 60_000, "5": 300_000, "15": 900_000, "60": 3_600_000, "240": 14_400_000, "D": 86_400_000}


def _get(path: str, params: dict, retries: int = 6) -> dict:
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "bybit-bot/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
            if data.get("retCode") == 0:
                return data["result"]
            last = RuntimeError(f"Bybit retCode={data.get('retCode')} msg={data.get('retMsg')}")
            if data.get("retCode") == 10006:  # Rate-Limit
                time.sleep(2 + attempt * 2)
                continue
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = e
        time.sleep(1 + attempt)
    raise RuntimeError(f"Bybit-Anfrage fehlgeschlagen: {url} ({last})")


def _parse(rows: list) -> list:
    return [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])] for r in rows]


def fetch_klines(symbol: str, category: str, interval: str = "60", years: float = 3.25,
                 cache_dir: str = "data/cache", refresh: bool = True, log=print) -> list:
    """category: 'spot' oder 'linear' (USDT-Perpetual). Gibt aelteste->neueste zurueck."""
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{category}_{symbol}_{interval}.json")
    step = INTERVAL_MS[interval]
    now = int(time.time() * 1000)
    target_start = now - int(years * 365 * 86_400_000)

    cached: list = []
    if os.path.exists(path):
        with open(path) as f:
            cached = json.load(f)
    have = {c[0]: c for c in cached}

    need_from = target_start
    if cached and cached[0][0] <= target_start + step * 24:
        need_from = cached[-1][0] + step if refresh else now
    if need_from < now - step:
        end = now
        while end > need_from:
            res = _get("/v5/market/kline", {"category": category, "symbol": symbol, "interval": interval,
                                            "end": end, "limit": 1000})
            rows = _parse(res.get("list", []))
            if not rows:
                break
            for r in rows:
                have[r[0]] = r
            oldest = min(r[0] for r in rows)
            if oldest >= end:
                break
            end = oldest - 1
            time.sleep(0.12)
        log(f"  {category} {symbol}: {len(have)} Kerzen geladen")

    candles = sorted(have.values(), key=lambda c: c[0])
    candles = [c for c in candles if c[0] + step <= now]          # nur geschlossene Kerzen
    candles = [c for c in candles if c[0] >= target_start - step * 800]  # Puffer fuer Indikator-Warmup
    with open(path, "w") as f:
        json.dump(candles, f)
    return candles


def fetch_funding(symbol: str, years: float = 3.25, cache_dir: str = "data/cache", log=print) -> list:
    """Funding-Rate-Historie (USDT-Perp): Liste [ts_ms, rate], aelteste zuerst."""
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"funding_{symbol}.json")
    now = int(time.time() * 1000)
    target_start = now - int(years * 365 * 86_400_000)
    have = {}
    if os.path.exists(path):
        with open(path) as f:
            have = {int(t): r for t, r in json.load(f)}
    low = min(have) if have else None
    end = now
    if have and low <= target_start + 86_400_000:
        end = now  # nur Neues holen, bis an den vorhandenen Bestand
        stop_at = max(have)
    else:
        stop_at = target_start
    while end > stop_at:
        res = _get("/v5/market/funding/history", {"category": "linear", "symbol": symbol,
                                                  "endTime": end, "limit": 200})
        rows = res.get("list", [])
        if not rows:
            break
        for r in rows:
            have[int(r["fundingRateTimestamp"])] = float(r["fundingRate"])
        oldest = min(int(r["fundingRateTimestamp"]) for r in rows)
        if oldest >= end:
            break
        end = oldest - 1
        time.sleep(0.12)
    out = sorted(have.items())
    with open(path, "w") as f:
        json.dump(out, f)
    log(f"  funding {symbol}: {len(out)} Eintraege")
    return [[t, r] for t, r in out]


def funding_per_candle(candle_ts: list, funding: list, interval_ms: int) -> list:
    """Summiert die Funding-Raten, die in die jeweilige Kerze fallen (Index passend zu candle_ts)."""
    out = [0.0] * len(candle_ts)
    j = 0
    for t, rate in funding:
        while j < len(candle_ts) - 1 and candle_ts[j + 1] <= t:
            j += 1
        if candle_ts[j] <= t < candle_ts[j] + interval_ms:
            out[j] += rate
    return out
