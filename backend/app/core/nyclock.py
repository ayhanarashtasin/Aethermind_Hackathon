"""New York clock for 1-minute bars.

The research code hard-codes the 2026 US DST window. This version uses the IANA tz database so it keeps working after
2026; tests/test_nyclock.py asserts it matches the hard-coded rule for every minute of 2026.
"""
from __future__ import annotations

from zoneinfo import ZoneInfo

import numpy as np

MIN_MS = 60_000
HOUR_MS = 3_600_000
DAY_MS = 86_400_000
NY = ZoneInfo("America/New_York")

_offset_cache: dict[int, int] = {}


def _offset_ms_for_hour(hour_ms: int) -> int:
    """UTC offset of New York (ms) at the given UTC hour. DST transitions happen on whole UTC hours."""
    off = _offset_cache.get(hour_ms)
    if off is None:
        from datetime import datetime, timezone
        dt = datetime.fromtimestamp(hour_ms / 1000, tz=timezone.utc).astimezone(NY)
        off = int(dt.utcoffset().total_seconds() * 1000)
        _offset_cache[hour_ms] = off
    return off


def ny_offset_ms(t_ms: np.ndarray) -> np.ndarray:
    t = np.asarray(t_ms, dtype=np.int64)
    hours = t // HOUR_MS * HOUR_MS
    uniq, inv = np.unique(hours, return_inverse=True)
    offs = np.array([_offset_ms_for_hour(int(h)) for h in uniq], dtype=np.int64)
    return offs[inv]


def ny_clock(t_ms: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(is_weekday Mon..Fri in NY, NY minute of day) for each UTC epoch-ms timestamp."""
    t = np.asarray(t_ms, dtype=np.int64)
    ny_ms = t + ny_offset_ms(t)
    ny_day = ny_ms // DAY_MS
    dow = (ny_day + 3) % 7          # 1970-01-01 was a Thursday -> Monday = 0
    is_wd = dow < 5
    ny_min = ((ny_ms % DAY_MS) // MIN_MS).astype(np.int32)
    return is_wd, ny_min
