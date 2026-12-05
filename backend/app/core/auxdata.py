"""Causal auxiliary series (open interest, premium index) for live bars.

Same rules as lab.data.aux, applied to in-memory series polled from Binance instead of parquet files:
- open interest: a 5-minute snapshot is known OI_LAG_MS after its timestamp; older than OI_STALE_MS counts as missing;
  zero rows are dropped;
- premium index: the latest *completed* 1-minute value at the decision instant; NaN when that source minute is missing.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np

MINUTE_MS = 60_000
OI_LAG_MS = 5 * MINUTE_MS
OI_STALE_MS = 10 * MINUTE_MS


@dataclass
class AuxSnapshot:
    prem_t: np.ndarray      # premium 1m open_time (sorted, unique)
    prem_c: np.ndarray      # premium 1m close
    oi_t: np.ndarray        # OI snapshot timestamp (sorted, unique, >0 only)
    oi_v: np.ndarray        # sum_open_interest


class AuxSeries:
    """Thread-safe store of polled premium-index klines and open-interest snapshots for one symbol."""

    def __init__(self):
        self._prem: dict[int, float] = {}
        self._oi: dict[int, float] = {}
        self._lock = threading.Lock()
        self.last_prem_ms: int | None = None
        self.last_oi_ms: int | None = None

    def add_premium(self, rows: list[tuple[int, float]]):
        with self._lock:
            for t, c in rows:
                self._prem[int(t)] = float(c)
            if self._prem:
                self.last_prem_ms = max(self._prem)

    def add_oi(self, rows: list[tuple[int, float]]):
        with self._lock:
            for t, v in rows:
                if v > 0:
                    self._oi[int(t)] = float(v)
            if self._oi:
                self.last_oi_ms = max(self._oi)

    def snapshot(self) -> AuxSnapshot:
        with self._lock:
            pt = np.array(sorted(self._prem), dtype=np.int64)
            pc = np.array([self._prem[k] for k in pt], dtype=np.float64)
            ot = np.array(sorted(self._oi), dtype=np.int64)
            ov = np.array([self._oi[k] for k in ot], dtype=np.float64)
        return AuxSnapshot(pt, pc, ot, ov)


def _last_known(known_ms: np.ndarray, at_ms: np.ndarray) -> np.ndarray:
    return np.searchsorted(known_ms, at_ms, side="right") - 1


def premium(bars) -> np.ndarray:
    key = ("aux_premium",)
    if key not in bars.cache:
        snap: AuxSnapshot = bars.aux
        t, p = (snap.prem_t, snap.prem_c) if snap is not None else (np.zeros(0, np.int64), np.zeros(0))
        expected = bars.close_ms.astype(np.int64) // MINUTE_MS * MINUTE_MS - MINUTE_MS
        if len(t):
            k = np.clip(np.searchsorted(t, expected), 0, len(t) - 1)
            bars.cache[key] = np.where(t[k] == expected, p[k], np.nan)
        else:
            bars.cache[key] = np.full(len(bars), np.nan)
    return bars.cache[key]


def oi_change(bars, lookback_min: int, lag_ms: int = OI_LAG_MS) -> np.ndarray:
    key = ("aux_doi", int(lookback_min), int(lag_ms))
    if key not in bars.cache:
        snap: AuxSnapshot = bars.aux
        ts, oi = (snap.oi_t, snap.oi_v) if snap is not None else (np.zeros(0, np.int64), np.zeros(0))
        at = bars.close_ms.astype(np.int64)

        def level(t):
            if len(ts) == 0:
                return np.full(len(t), np.nan), np.full(len(t), -1, np.int64)
            k = _last_known(ts + lag_ms, t)
            kc = np.clip(k, 0, len(ts) - 1)
            ok = (k >= 0) & (t - (ts[kc] + lag_ms) <= OI_STALE_MS - lag_ms)
            return np.where(ok, oi[kc], np.nan), np.where(ok, k, -1)

        now, k_now = level(at)
        then, k_then = level(at - lookback_min * MINUTE_MS)
        with np.errstate(divide="ignore", invalid="ignore"):
            bars.cache[key] = np.where((k_now > k_then) & (then > 0), now / then - 1.0, np.nan)
    return bars.cache[key]
