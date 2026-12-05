"""Shared LuxAlgo equity-perp feature library for the AAPL/GOOGL lab strategies.

Extracted verbatim from the research notes (ideas/eq_lux_lib.py and ideas/hype_luxalgo_matrix/luxalgo_lib.py as
quoted in research_notes/*_strategy.md). Changes from the research source, and nothing else:
- imports point at backend.app.core (lab.features, lab.data.aux and Signals ported verbatim there);
- _ny_clock uses the IANA tz database instead of the hard-coded 2026 DST window (identical output in 2026,
  asserted by tests/test_nyclock.py) so the strategies keep working after March 2027.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import talib
from numba import njit

from backend.app.core import auxdata as aux  # "aux" is a reserved file name on Windows
from backend.app.core import features as F
from backend.app.core.nyclock import ny_clock as _ny_clock_tz
from backend.app.core.signals import Signals  # noqa: F401  (re-exported for strategy modules)

MIN_MS = 60_000
DAY_MS = 86_400_000
# 2026 US DST window in UTC epoch milliseconds:
# Spring forward: 2026-03-08 07:00 UTC (2:00 AM EST -> 3:00 AM EDT, offset becomes -4h)
# Fall back:      2026-11-01 06:00 UTC (2:00 AM EDT -> 1:00 AM EST, offset becomes -5h)
_DST_2026_START_MS = 1772953200000
_DST_2026_END_MS = 1793512800000


def rolling_mean(x: np.ndarray, n: int) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    out = np.full(len(x), np.nan, dtype=np.float64)
    if len(x) < n:
        return out
    cs = np.cumsum(np.where(np.isfinite(x), x, 0.0))
    ok = np.cumsum(np.isfinite(x).astype(np.int64))
    s = cs[n - 1 :] - np.r_[0.0, cs[:-n]]
    c = ok[n - 1 :] - np.r_[0, ok[:-n]]
    with np.errstate(invalid="ignore", divide="ignore"):
        out[n - 1 :] = np.where(c == n, s / n, np.nan)
    return out


@njit(cache=True)
def _supertrend_numba(h: np.ndarray, l: np.ndarray, c: np.ndarray, atr: np.ndarray, mult: float) -> np.ndarray:
    n = len(c)
    out = np.zeros(n, dtype=np.float64)
    up = np.full(n, np.nan)
    lo = np.full(n, np.nan)
    st = np.full(n, np.nan)
    for t in range(n):
        a = atr[t]
        if np.isnan(a):
            continue
        hl2 = 0.5 * (h[t] + l[t])
        ub = hl2 + mult * a
        lb = hl2 - mult * a
        if t > 0 and not np.isnan(lo[t - 1]):
            plb, pub = lo[t - 1], up[t - 1]
            lb = lb if (lb > plb or c[t - 1] < plb) else plb
            ub = ub if (ub < pub or c[t - 1] > pub) else pub
            d = (-1 if c[t] > ub else 1) if st[t - 1] == pub else (1 if c[t] < lb else -1)
        else:
            d = 1
        lo[t], up[t] = lb, ub
        st[t] = lb if d == -1 else ub
        out[t] = 1.0 if d == -1 else -1.0
    return out


@njit(cache=True)
def _vol_regime_numba(ratio: np.ndarray, hi: float = 1.25, lo: float = 0.80,
                      hyst: float = 0.10, confirm: int = 2) -> np.ndarray:
    """LuxAlgo Volatility Regime Switches (+1 Stressed, 0 Normal, -1 Quiet) with hysteresis & dwell confirmation."""
    n = len(ratio)
    state = np.zeros(n, dtype=np.float64)
    cur = 0
    cand = 0
    run = 0
    for t in range(n):
        r = ratio[t]
        if np.isnan(r):
            state[t] = 0.0
            continue
        target = cur
        if cur == 0:
            if r >= hi:
                target = 1
            elif r <= lo:
                target = -1
        elif cur == 1:
            if r <= lo:
                target = -1
            elif r < hi - hyst:
                target = 0
        else:  # cur == -1
            if r >= hi:
                target = 1
            elif r > lo + hyst:
                target = 0
        if target != cur:
            if target == cand:
                run += 1
            else:
                cand = target
                run = 1
            if run >= confirm:
                cur = cand
                run = 0
        else:
            cand = cur
            run = 0
        state[t] = float(cur)
    return state


@njit(cache=True)
def _asf_numba(src: np.ndarray, atr: np.ndarray, length: int) -> np.ndarray:
    """LuxAlgo Omni-Flow Adaptive Spectral Filter (`asf`)."""
    n = len(src)
    out = np.full(n, np.nan, dtype=np.float64)
    alpha = 2.0 / (length + 1.0)
    prev = np.nan
    for t in range(1, n):
        s = src[t]
        sp = src[t - 1]
        a = atr[t]
        if np.isnan(s) or np.isnan(sp) or np.isnan(a):
            continue
        if np.isnan(prev):
            prev = s
            out[t] = prev
            continue
        ad_a = min(1.0, alpha * (abs(s - sp) / max(a, 1e-9)))
        prev = prev + ad_a * (s - prev)
        out[t] = prev
    return out


def _warmup_numba() -> None:
    """Pre-compile Numba kernels at import time so first call inside guarded signals() never triggers entry_points() I/O."""
    a = np.linspace(10.0, 12.0, 64, dtype=np.float64)
    atr = np.full(64, 0.15, dtype=np.float64)
    _supertrend_numba(a + 0.1, a - 0.1, a, atr, 2.5)
    _vol_regime_numba(np.ones(64, dtype=np.float64))
    _asf_numba(a, atr, 14)


_warmup_numba()


def _ro(arr: np.ndarray) -> np.ndarray:
    arr.setflags(write=False)
    return arr


def _ny_clock(bars) -> tuple[np.ndarray, np.ndarray]:
    """Return (is_weekday[bool], ny_minute_of_day[int]) from UTC ms (IANA America/New_York)."""
    key = ("eq_ny_clock",)
    if key in bars.cache:
        return bars.cache[key]
    is_wd, ny_min = _ny_clock_tz(np.asarray(bars.t, dtype=np.int64))
    res = (_ro(is_wd), _ro(ny_min))
    bars.cache[key] = res
    return res


def _base(bars) -> dict:
    key = ("eq_base",)
    if key in bars.cache:
        return bars.cache[key]
    is_wd, ny_min = _ny_clock(bars)
    act_euus = _ro(is_wd & (ny_min >= 4 * 60) & (ny_min < 16 * 60))
    act_rth = _ro(is_wd & (ny_min >= 9 * 60 + 30) & (ny_min < 16 * 60))

    atr1h = _ro(F.htf_atr(bars, 60, 14).copy())
    ema1h50 = _ro(F.htf_ema(bars, 60, 50).copy())
    ema1h100 = _ro(F.htf_ema(bars, 60, 100).copy())
    ema1h200 = _ro(F.htf_ema(bars, 60, 200).copy())

    x240 = F.htf(bars, 240)
    st4 = x240.align(_supertrend_numba(x240.h, x240.l, x240.c, talib.ATR(x240.h, x240.l, x240.c, 10), 2.5))
    a240 = talib.ATR(x240.h, x240.l, x240.c, 14) / np.where(x240.c > 0, x240.c, np.nan)
    vrs4 = x240.align(_vol_regime_numba(a240 / np.where(rolling_mean(a240, 30) > 0, rolling_mean(a240, 30), np.nan)))

    vw, vwsd = F.day_vwap(bars)
    vwz = _ro((bars.c - vw) / np.where(vwsd > 0, vwsd, np.nan))
    valid = _ro(np.isfinite(atr1h) & np.isfinite(ema1h200))

    stop_w = _ro(np.maximum(5.0 * atr1h, 0.025 * bars.c))
    stop_cat = _ro(np.maximum(8.0 * atr1h, 0.035 * bars.c))

    out = {
        "is_wd": is_wd,
        "ny_min": ny_min,
        "act_euus": act_euus,
        "act_rth": act_rth,
        "atr1h": atr1h,
        "up50": _ro(bars.c > ema1h50),
        "dn50": _ro(bars.c < ema1h50),
        "up100": _ro(bars.c > ema1h100),
        "dn100": _ro(bars.c < ema1h100),
        "up200": _ro(bars.c > ema1h200),
        "dn200": _ro(bars.c < ema1h200),
        "up4": _ro(st4 > 0),
        "dn4": _ro(st4 < 0),
        "vcalm4": _ro(vrs4 <= 0.0),
        "vwz": vwz,
        "valid": valid,
        "stop_w": stop_w,
        "stop_cat": stop_cat,
    }
    bars.cache[key] = out
    return out


def _aux_bundle(bars) -> dict:
    key = ("eq_aux",)
    if key in bars.cache:
        return bars.cache[key]
    prem = _ro(aux.premium(bars) * 1e4)
    doi60 = _ro(aux.oi_change(bars, 60))
    doi120 = _ro(aux.oi_change(bars, 120))
    doi240 = _ro(aux.oi_change(bars, 240))
    out = {"prem": prem, "doi60": doi60, "doi120": doi120, "doi240": doi240}
    bars.cache[key] = out
    return out


def _w2_gates(bars) -> dict:
    """Causal active-session (06:00-17:00 UTC, 04:00-12:00 NY weekday) and causal 1h NATR >= trailing p35 gates."""
    key = ("eq_w2_gates",)
    if key in bars.cache:
        return bars.cache[key]
    b = _base(bars)
    utc_h = (np.asarray(bars.t, dtype=np.int64) % DAY_MS) // 3_600_000
    eu_us = _ro((utc_h >= 6) & (utc_h < 17))
    ny_am = _ro(b["is_wd"] & (b["ny_min"] >= 4 * 60) & (b["ny_min"] < 12 * 60))
    natr1h = b["atr1h"] / np.where(bars.c > 0, bars.c, np.nan)
    x60 = F.htf(bars, 60)
    natr_q = x60.align(
        pd.Series(talib.ATR(x60.h, x60.l, x60.c, 14) / np.where(x60.c > 0, x60.c, np.nan))
        .rolling(240, min_periods=48)
        .quantile(0.35)
        .to_numpy()
    )
    vol_ok = _ro(np.isfinite(natr_q) & (natr1h >= natr_q))
    out = {"eu_us": eu_us, "ny_am": ny_am, "vol_ok": vol_ok}
    bars.cache[key] = out
    return out


def _tf_w2(bars, tf: int) -> dict:
    """Causal Wave 2 multi-timeframe oscillator, channel, and orderflow features."""
    key = ("eq_tf_w2", tf)
    if key in bars.cache:
        return bars.cache[key]
    x = F.htf(bars, tf)
    oc = _ro(F.on_htf_close(bars, tf))
    r2 = _ro(x.align(talib.RSI(x.c, 2)))
    r3 = _ro(x.align(talib.RSI(x.c, 3)))
    r6 = _ro(x.align(talib.RSI(x.c, 6)))
    s20 = x.align(talib.SMA(x.c, 20))
    sd20 = x.align(talib.STDDEV(x.c, 20))
    z20 = _ro((bars.c - s20) / np.where(sd20 > 0, sd20, np.nan))
    cci = _ro(x.align(talib.CCI(x.h, x.l, x.c, 20)))
    mfi = _ro(x.align(talib.MFI(x.h, x.l, x.c, x.v, 14)))
    ema20 = x.align(talib.EMA(x.c, 20))
    a20 = x.align(talib.ATR(x.h, x.l, x.c, 20))
    kc_hi = _ro(ema20 + 1.5 * a20)
    kc_lo = _ro(ema20 - 1.5 * a20)
    tbv_sum = talib.SUM(np.asarray(bars.tbv, dtype=np.float64), tf)
    v_sum = talib.SUM(np.asarray(bars.v, dtype=np.float64), tf)
    dr = _ro((2.0 * tbv_sum - v_sum) / np.where(v_sum > 0, v_sum, np.nan))
    o = _ro(x.align(x.o))
    out = {
        "oc": oc, "r2": r2, "r3": r3, "r6": r6, "z20": z20,
        "cci": cci, "mfi": mfi, "kc_hi": kc_hi, "kc_lo": kc_lo, "dr": dr, "o": o,
    }
    bars.cache[key] = out
    return out


def _w3_googl_gates(bars) -> dict:
    """Causal NY afternoon window and 24h non-parabolic surge gate (< +2.5% over prior 24 completed 1h bars)."""
    key = ("eq_w3_googl_gates",)
    if key in bars.cache:
        return bars.cache[key]
    b = _base(bars)
    ny_pm = _ro(b["is_wd"] & (b["ny_min"] >= 12 * 60) & (b["ny_min"] < 18 * 60))
    x60 = F.htf(bars, 60)
    prev24 = F.shift(x60.c, 24)
    with np.errstate(divide="ignore", invalid="ignore"):
        ret24h = x60.align(x60.c / np.where(prev24 > 0, prev24, np.nan) - 1.0)
    no_surge = _ro(np.isfinite(ret24h) & (ret24h < 0.025))
    out = {"ny_pm": ny_pm, "no_surge": no_surge}
    bars.cache[key] = out
    return out


def _tf(bars, tf: int) -> dict:
    key = ("eq_tf", tf)
    if key in bars.cache:
        return bars.cache[key]
    x = F.htf(bars, tf)
    oc = _ro(F.on_htf_close(bars, tf))
    r2 = _ro(x.align(talib.RSI(x.c, 2)))
    r3 = _ro(x.align(talib.RSI(x.c, 3)))
    r6 = _ro(x.align(talib.RSI(x.c, 6)))
    s20 = x.align(talib.SMA(x.c, 20))
    sd20 = x.align(talib.STDDEV(x.c, 20))
    z20 = _ro((bars.c - s20) / np.where(sd20 > 0, sd20, np.nan))
    ema20 = _ro(x.align(talib.EMA(x.c, 20)))
    kc_lo = _ro(ema20 - 1.5 * x.align(talib.ATR(x.h, x.l, x.c, 20)))
    o_al = _ro(x.align(x.o))
    l_al = _ro(x.align(x.l))
    ll10 = _ro(x.align(F.shift(talib.MIN(x.l, 10), 1)))
    asf = _ro(x.align(_asf_numba(x.c, talib.ATR(x.h, x.l, x.c, 14), 14)))
    out = {
        "oc": oc, "r2": r2, "r3": r3, "r6": r6, "z20": z20,
        "ema20": ema20, "kc_lo": kc_lo, "o": o_al, "l": l_al, "ll10": ll10, "asf": asf,
    }
    bars.cache[key] = out
    return out
