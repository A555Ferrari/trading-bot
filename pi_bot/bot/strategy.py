"""Signal-Logik. Reine Funktionen, Signale nur auf GESCHLOSSENEN Kerzen (Index i = zuletzt geschlossene).

Strategien (ema_cross/rsi_pullback/donchian/sma_trend = Trend, dip_buy = Dip-Kauf mit Zeit-Ausstieg):
  ema_cross    : EMA20 kreuzt EMA50, Kurs auf der Trendseite der EMA200, RSI-Fenster (Long 40-70, Short 30-60)
                 Ausstieg zusaetzlich bei Gegen-Kreuzung.
  rsi_pullback : Trend (EMA50 > EMA200, Kurs > EMA200), RSI(14) war < 35 und dreht nach oben (Short spiegelverkehrt).
Gemeinsamer Volatilitaetsfilter: ATR/Kurs muss zwischen dem 10. und 90. Perzentil der letzten 500 Kerzen liegen.
Stop-Loss = sl_atr x ATR(14), Take-Profit = rr x Stop-Abstand.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from . import indicators as ind


@dataclass(frozen=True)
class Params:
    name: str = "rsi_pullback"
    sl_atr: float = 1.5
    rr: float = 2.0
    vol_filter: bool = True
    # ema_cross
    rsi_lo: float = 40.0
    rsi_hi: float = 70.0
    # rsi_pullback
    rsi_long_below: float = 35.0
    rsi_short_above: float = 65.0
    # donchian (Ausbruch): Einstieg ueber dem n_in-Kerzen-Hoch, Ausstieg unter dem n_out-Kerzen-Tief
    n_in: int = 120
    n_out: int = 60
    trail: bool = False      # Stop wird mit sl_atr x ATR unter dem Schlusskurs nachgezogen (nie zurueck)
    # dip_buy (1h-Kerzen): Einstieg nach Kursfall von mindestens dip_pct % innerhalb von dip_bars Kerzen,
    # Ausstieg nach hold_bars Kerzen (Zeit-Ausstieg, kein Stop-Loss - so wurde es im Backtest getestet).
    dip_pct: float = 5.0
    dip_bars: int = 3
    hold_bars: int = 24
    tp_pct: float = 0.0      # dip_buy: Take-Profit in % ueber dem Einstieg (0 = aus, nur Zeit-Ausstieg)

    def with_(self, **kw) -> "Params":
        return replace(self, **kw)


DEFAULTS = {
    "ema_cross": Params(name="ema_cross", sl_atr=2.0, rr=2.0),
    "rsi_pullback": Params(name="rsi_pullback", sl_atr=1.5, rr=2.0),
    # 4h-Kerzen: 120 Kerzen = 20 Tage, 60 Kerzen = 10 Tage. Kein festes Take-Profit (rr=0): Trend laufen lassen.
    "donchian": Params(name="donchian", sl_atr=3.0, rr=0.0, vol_filter=False, n_in=120, n_out=60, trail=True),
    # SMA-Trend (4h): SMA(n_in) kreuzt SMA(n_out) -> Einstieg in Kreuzungsrichtung, Ausstieg bei Gegen-Kreuzung,
    # Stop 3xATR nachgezogen. Perp: Long+Short. Spot: nur Long.
    "sma_trend": Params(name="sma_trend", sl_atr=3.0, rr=0.0, vol_filter=False, n_in=10, n_out=100, trail=True),
    # Dip-Kauf (1h): Schluss >= 5 % unter dem Schluss 3 Kerzen davor -> Kauf, Verkauf nach 24 Kerzen. Kein Stop.
    "dip_buy": Params(name="dip_buy", sl_atr=0.0, rr=0.0, vol_filter=False, trail=False,
                      dip_pct=5.0, dip_bars=3, hold_bars=24),
}


def _sma(x: dict, n: int) -> list:
    cache = x.setdefault("_sma", {})
    if n not in cache:
        c = x["c"]
        out, run = [math.nan] * len(c), 0.0
        for k, v in enumerate(c):
            run += v
            if k >= n:
                run -= c[k - n]
            if k >= n - 1:
                out[k] = run / n
        cache[n] = out
    return cache[n]


def build_indicators(candles: list, vol_lookback: int = 500, vol_low: float = 10.0, vol_high: float = 90.0) -> dict:
    o = [c[1] for c in candles]
    h = [c[2] for c in candles]
    l = [c[3] for c in candles]
    c = [c[4] for c in candles]
    a = ind.atr(h, l, c, 14)
    atr_pct = [(a[i] / c[i]) if not math.isnan(a[i]) else ind.NAN for i in range(len(c))]
    lo, hi = ind.rolling_bands(atr_pct, vol_lookback, vol_low, vol_high)
    return {"o": o, "h": h, "l": l, "c": c, "e20": ind.ema(c, 20), "e50": ind.ema(c, 50),
            "e200": ind.ema(c, 200), "rsi": ind.rsi(c, 14), "atr": a,
            "atr_pct": atr_pct, "vol_lo": lo, "vol_hi": hi}


def _ok(*vals) -> bool:
    return all(not math.isnan(v) for v in vals)


def vol_ok(x: dict, i: int) -> bool:
    if not _ok(x["atr_pct"][i], x["vol_lo"][i], x["vol_hi"][i]):
        return False
    return x["vol_lo"][i] <= x["atr_pct"][i] <= x["vol_hi"][i]


def signal(x: dict, i: int, p: Params, allow_short: bool):
    """'long' | 'short' | None fuer die geschlossene Kerze i."""
    if i < 1:
        return None
    if p.name == "dip_buy":                      # nur Long (Spot)
        if i < p.dip_bars:
            return None
        c = x["c"]
        if not _ok(c[i], c[i - p.dip_bars]):
            return None
        return "long" if c[i] <= c[i - p.dip_bars] * (1 - p.dip_pct / 100.0) else None
    if p.name == "sma_trend":
        f, sl = _sma(x, p.n_in), _sma(x, p.n_out)
        if not _ok(f[i], sl[i], f[i - 1], sl[i - 1], x["atr"][i]):
            return None
        if f[i] > sl[i] and f[i - 1] <= sl[i - 1]:
            return "long"
        if allow_short and f[i] < sl[i] and f[i - 1] >= sl[i - 1]:
            return "short"
        return None
    if p.name == "donchian":
        c = x["c"]
        if i < p.n_in + 1 or not _ok(c[i], x["atr"][i]):
            return None
        return "long" if c[i] > max(c[i - p.n_in:i]) else None   # nur Long (Spot)
    c, e20, e50, e200, r = x["c"], x["e20"], x["e50"], x["e200"], x["rsi"]
    if not _ok(c[i], e50[i], e200[i], r[i], r[i - 1], x["atr"][i]):
        return None
    if p.vol_filter and not vol_ok(x, i):
        return None

    if p.name == "ema_cross":
        if not _ok(e20[i], e20[i - 1], e50[i - 1]):
            return None
        up = e20[i - 1] <= e50[i - 1] and e20[i] > e50[i]
        down = e20[i - 1] >= e50[i - 1] and e20[i] < e50[i]
        if up and c[i] > e200[i] and p.rsi_lo < r[i] < p.rsi_hi:
            return "long"
        if allow_short and down and c[i] < e200[i] and (100 - p.rsi_hi) < r[i] < (100 - p.rsi_lo):
            return "short"
        return None

    if p.name == "rsi_pullback":
        if e50[i] > e200[i] and c[i] > e200[i] and r[i - 1] < p.rsi_long_below and r[i] > r[i - 1]:
            return "long"
        if allow_short and e50[i] < e200[i] and c[i] < e200[i] and r[i - 1] > p.rsi_short_above and r[i] < r[i - 1]:
            return "short"
        return None
    raise ValueError(f"Unbekannte Strategie: {p.name}")


def exit_signal(x: dict, i: int, p: Params, side: str) -> bool:
    """Zusaetzlicher Ausstieg: ema_cross = Gegen-Kreuzung, donchian = Schluss unter dem n_out-Kerzen-Tief."""
    if p.name == "sma_trend":
        f, sl = _sma(x, p.n_in), _sma(x, p.n_out)
        if not _ok(f[i], sl[i]):
            return False
        return f[i] < sl[i] if side == "long" else f[i] > sl[i]
    if p.name == "donchian":
        c = x["c"]
        return side == "long" and i >= p.n_out + 1 and c[i] < min(c[i - p.n_out:i])
    if p.name != "ema_cross" or i < 1:
        return False
    e20, e50 = x["e20"], x["e50"]
    if not _ok(e20[i], e20[i - 1], e50[i], e50[i - 1]):
        return False
    if side == "long":
        return e20[i - 1] >= e50[i - 1] and e20[i] < e50[i]
    return e20[i - 1] <= e50[i - 1] and e20[i] > e50[i]


def time_exit(p: Params, entry_ts: int, candle_ts: int, step: int) -> bool:
    """dip_buy: True, sobald seit dem Einstieg (Open der Einstiegskerze) hold_bars Kerzen vergangen sind.
    candle_ts = Beginn der soeben geschlossenen Kerze. Verkauf dann zum Open der naechsten Kerze."""
    return p.name == "dip_buy" and candle_ts + step >= entry_ts + p.hold_bars * step


def take_profit(p: Params, entry: float, candle: list, entry_ts: int):
    """dip_buy mit tp_pct > 0: Fuellpreis, wenn das Hoch der soeben geschlossenen Kerze den Take-Profit beruehrt hat,
    sonst None. Kerzen vor dem Einstieg zaehlen nicht. Gap ueber dem Level: Fuellung zum Open (nie schlechter als das Level)."""
    if p.name != "dip_buy" or not p.tp_pct or p.tp_pct <= 0 or candle[0] < entry_ts:
        return None
    level = entry * (1 + p.tp_pct / 100.0)
    return max(level, candle[1]) if candle[2] >= level else None


def stops(entry: float, atr_value: float, side: str, p: Params):
    """(stop_loss, take_profit, abstand) aus ATR und Chance-Risiko."""
    dist = p.sl_atr * atr_value
    if side == "long":
        return entry - dist, (entry + p.rr * dist) if p.rr > 0 else None, dist
    return entry + dist, (entry - p.rr * dist) if p.rr > 0 else None, dist
