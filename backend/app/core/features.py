"""Causal feature library. Every value at bar i uses bars <= i only; higher-timeframe values become available when
the higher-timeframe bar has closed. Results are cached on the Bars object, so many variants share the work."""
from __future__ import annotations

import numpy as np
import talib

from backend.app.core.bars import Bars

MINUTE_MS = 60_000


def _cached(bars: Bars, key: tuple, fn):
    if key not in bars.cache:
        bars.cache[key] = fn()
    return bars.cache[key]


def _src(bars: Bars, src: str) -> np.ndarray:
    return {"c": bars.c, "o": bars.o, "h": bars.h, "l": bars.l, "hl2": (bars.h + bars.l) / 2,
            "hlc3": (bars.h + bars.l + bars.c) / 3}[src]


def ema(bars: Bars, n: int, src: str = "c") -> np.ndarray:
    return _cached(bars, ("ema", n, src), lambda: talib.EMA(_src(bars, src), timeperiod=n))


def sma(bars: Bars, n: int, src: str = "c") -> np.ndarray:
    return _cached(bars, ("sma", n, src), lambda: talib.SMA(_src(bars, src), timeperiod=n))


def rsi(bars: Bars, n: int) -> np.ndarray:
    return _cached(bars, ("rsi", n), lambda: talib.RSI(bars.c, timeperiod=n))


def atr(bars: Bars, n: int) -> np.ndarray:
    return _cached(bars, ("atr", n), lambda: talib.ATR(bars.h, bars.l, bars.c, timeperiod=n))


def adx(bars: Bars, n: int) -> np.ndarray:
    return _cached(bars, ("adx", n), lambda: talib.ADX(bars.h, bars.l, bars.c, timeperiod=n))


def highest(bars: Bars, n: int, src: str = "h") -> np.ndarray:
    """Max over bars i-n+1..i (includes the current, closed bar)."""
    return _cached(bars, ("max", n, src), lambda: talib.MAX(_src(bars, src), timeperiod=n))


def lowest(bars: Bars, n: int, src: str = "l") -> np.ndarray:
    return _cached(bars, ("min", n, src), lambda: talib.MIN(_src(bars, src), timeperiod=n))


def shift(x: np.ndarray, k: int = 1) -> np.ndarray:
    """Value k bars ago (k >= 1); NaN where unavailable. Negative k (the future) is refused."""
    if k < 0:
        raise ValueError("shift(k<0) reads the future")
    out = np.full_like(x, np.nan, dtype=np.float64)
    if k < len(x):
        out[k:] = x[: len(x) - k]
    return out


def ret(bars: Bars, n: int) -> np.ndarray:
    """Close-to-close return over n bars."""
    return _cached(bars, ("ret", n), lambda: bars.c / shift(bars.c, n) - 1.0)


def zscore(x: np.ndarray, n: int) -> np.ndarray:
    m = talib.SMA(x, timeperiod=n)
    s = talib.STDDEV(x, timeperiod=n)
    with np.errstate(divide="ignore", invalid="ignore"):
        return (x - m) / s


def bbands(bars: Bars, n: int, k: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return _cached(bars, ("bb", n, k), lambda: talib.BBANDS(bars.c, timeperiod=n, nbdevup=k, nbdevdn=k, matype=0))


def day_vwap(bars: Bars) -> tuple[np.ndarray, np.ndarray]:
    """UTC-day anchored VWAP and volume-weighted standard deviation of the typical price, through bar i's close."""
    def build():
        tp = (bars.h + bars.l + bars.c) / 3
        day = bars.t // 86_400_000
        start = np.r_[True, day[1:] != day[:-1]]
        grp = np.cumsum(start) - 1
        v = bars.v

        def cum(x):
            cs = np.cumsum(x)
            base = np.r_[0.0, cs][np.flatnonzero(start)]
            return cs - base[grp]
        cv, cpv, cp2v = cum(v), cum(tp * v), cum(tp * tp * v)
        with np.errstate(divide="ignore", invalid="ignore"):
            vw = cpv / cv
            sd = np.sqrt(np.maximum(cp2v / cv - vw * vw, 0.0))
        vw[cv <= 0] = np.nan
        sd[cv <= 0] = np.nan
        return vw, sd
    return _cached(bars, ("day_vwap",), build)


def minute_of_day(bars: Bars) -> np.ndarray:
    return (bars.t % 86_400_000) // MINUTE_MS


class HTF:
    """Higher-timeframe bars built from the base bars (1-minute grid by default). Period p covers [p*P, (p+1)*P)."""

    def __init__(self, bars: Bars, minutes: int):
        P = minutes * MINUTE_MS
        pid = bars.t // P
        first = np.r_[0, np.flatnonzero(pid[1:] != pid[:-1]) + 1]
        self.pid = pid[first]
        self.o = bars.o[first]
        self.h = np.maximum.reduceat(bars.h, first)
        self.l = np.minimum.reduceat(bars.l, first)
        self.c = bars.c[np.r_[first[1:] - 1, len(bars) - 1]]
        self.v = np.add.reduceat(bars.v, first)
        # last HTF period fully closed at bar i's close: (close time of bar i) // P - 1
        done = bars.close_ms // P - 1
        self.idx = np.searchsorted(self.pid, done, side="right") - 1     # -1 = none yet
        self.idx[(self.idx >= 0) & (self.pid[np.clip(self.idx, 0, None)] > done)] = -1
        self.minutes = minutes

    def align(self, values: np.ndarray) -> np.ndarray:
        """Per 1-minute bar: the value of the last closed HTF bar."""
        out = np.full(len(self.idx), np.nan)
        ok = self.idx >= 0
        out[ok] = np.asarray(values, float)[self.idx[ok]]
        return out


def htf(bars: Bars, minutes: int) -> HTF:
    return _cached(bars, ("htf", minutes), lambda: HTF(bars, minutes))


def htf_ema(bars: Bars, minutes: int, n: int) -> np.ndarray:
    """EMA of higher-timeframe closes, value of the last closed HTF bar at each 1-minute bar."""
    def build():
        x = htf(bars, minutes)
        return x.align(talib.EMA(x.c, timeperiod=n))
    return _cached(bars, ("htf_ema", minutes, n), build)


def htf_rsi(bars: Bars, minutes: int, n: int) -> np.ndarray:
    def build():
        x = htf(bars, minutes)
        return x.align(talib.RSI(x.c, timeperiod=n))
    return _cached(bars, ("htf_rsi", minutes, n), build)


def htf_atr(bars: Bars, minutes: int, n: int) -> np.ndarray:
    def build():
        x = htf(bars, minutes)
        return x.align(talib.ATR(x.h, x.l, x.c, timeperiod=n))
    return _cached(bars, ("htf_atr", minutes, n), build)


def htf_adx(bars: Bars, minutes: int, n: int) -> np.ndarray:
    def build():
        x = htf(bars, minutes)
        return x.align(talib.ADX(x.h, x.l, x.c, timeperiod=n))
    return _cached(bars, ("htf_adx", minutes, n), build)


def on_htf_close(bars: Bars, minutes: int) -> np.ndarray:
    """True on the 1-minute bar whose close completes a higher-timeframe bar."""
    P = minutes * MINUTE_MS
    return (bars.close_ms % P) == 0
