"""Indikatoren in reinem Python (keine Abhaengigkeiten). Warm-up-Werte sind NaN."""
from __future__ import annotations

import bisect
import math

NAN = float("nan")


def ema(values: list, n: int) -> list:
    out = [NAN] * len(values)
    if len(values) < n:
        return out
    k = 2.0 / (n + 1)
    s = sum(values[:n]) / n
    out[n - 1] = s
    for i in range(n, len(values)):
        s = values[i] * k + s * (1 - k)
        out[i] = s
    return out


def rsi(closes: list, n: int = 14) -> list:
    """Wilder-RSI."""
    out = [NAN] * len(closes)
    if len(closes) <= n:
        return out
    gain = loss = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gain += max(d, 0.0)
        loss += max(-d, 0.0)
    gain /= n
    loss /= n
    out[n] = 100.0 if loss == 0 else 100.0 - 100.0 / (1 + gain / loss)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        gain = (gain * (n - 1) + max(d, 0.0)) / n
        loss = (loss * (n - 1) + max(-d, 0.0)) / n
        out[i] = 100.0 if loss == 0 else 100.0 - 100.0 / (1 + gain / loss)
    return out


def atr(highs: list, lows: list, closes: list, n: int = 14) -> list:
    """Wilder-ATR."""
    out = [NAN] * len(closes)
    if len(closes) <= n:
        return out
    tr = [highs[0] - lows[0]]
    for i in range(1, len(closes)):
        tr.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    a = sum(tr[1:n + 1]) / n
    out[n] = a
    for i in range(n + 1, len(closes)):
        a = (a * (n - 1) + tr[i]) / n
        out[i] = a
    return out


def rolling_bands(x: list, lookback: int, low_pct: float, high_pct: float):
    """Perzentil-Baender ueber die VORHERIGEN `lookback` Werte (ohne aktuellen -> kein Lookahead)."""
    lo = [NAN] * len(x)
    hi = [NAN] * len(x)
    window: list = []
    sorted_w: list = []
    for i, v in enumerate(x):
        if len(sorted_w) >= max(50, lookback // 5):
            lo[i] = sorted_w[int(low_pct / 100.0 * (len(sorted_w) - 1))]
            hi[i] = sorted_w[int(high_pct / 100.0 * (len(sorted_w) - 1))]
        if not math.isnan(v):
            window.append(v)
            bisect.insort(sorted_w, v)
            if len(window) > lookback:
                old = window.pop(0)
                del sorted_w[bisect.bisect_left(sorted_w, old)]
    return lo, hi
