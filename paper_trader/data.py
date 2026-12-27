"""Kursdaten von der öffentlichen Binance-API (keine Auth nötig, nur Lesezugriff)."""

from __future__ import annotations

import urllib.request
import json
import time
from typing import List, Dict, Optional

BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"


def _parse_candles(raw: list) -> List[Dict]:
    return [
        {
            "open_time": row[0],
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
        }
        for row in raw
    ]


def fetch_klines(symbol: str, interval: str, limit: int,
                  end_time_ms: Optional[int] = None) -> List[Dict]:
    """Holt historische Candles für ein Symbol, z.B. BTCUSDT (max. 1000 pro Aufruf)."""
    url = f"{BINANCE_KLINES_URL}?symbol={symbol}&interval={interval}&limit={limit}"
    if end_time_ms is not None:
        url += f"&endTime={end_time_ms}"
    with urllib.request.urlopen(url, timeout=10) as resp:
        raw = json.loads(resp.read().decode())
    return _parse_candles(raw)


def fetch_extended_klines(symbol: str, interval: str, total_candles: int) -> List[Dict]:
    """Holt mehr als 1000 Candles durch mehrere paginierte Anfragen (rückwärts in der Zeit).

    Für Backtests über längere Zeiträume (mehrere Marktphasen statt nur der
    letzten ~41 Tage), da Binance pro Aufruf max. 1000 Candles liefert.
    """
    all_candles: List[Dict] = []
    end_time = None
    remaining = total_candles

    while remaining > 0:
        limit = min(1000, remaining)
        batch = fetch_klines(symbol, interval, limit, end_time_ms=end_time)
        if not batch:
            break
        all_candles = batch + all_candles
        end_time = batch[0]["open_time"] - 1
        remaining -= len(batch)
        if len(batch) < limit:
            break
        time.sleep(0.2)  # nicht die öffentliche API zuspammen

    return all_candles


def fetch_last_price(symbol: str) -> float:
    """Aktueller Kurs eines Symbols."""
    candles = fetch_klines(symbol, interval="1m", limit=1)
    return candles[-1]["close"]
