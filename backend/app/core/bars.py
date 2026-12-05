"""Lab-compatible 1-minute bars and a growable live bar series.

`Bars` mirrors the fields of `lab.data.dataset.Bars` that the strategy code reads (t, o, h, l, c, v, tbv, close_ms,
cache, symbol). Index i is the minute starting at t[i]; its close is final at t[i] + 60_000 - 1, and a decision on it
is taken at close_ms = t[i] + 60_000.

`BarSeries` holds the live grid. Missing minutes are filled with a flat bar at the last close (volume 0, gap=True),
the same convention the lab uses, so the grid stays contiguous and higher-timeframe aggregation stays aligned.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

import numpy as np

MINUTE_MS = 60_000


@dataclass
class Bars:
    symbol: str
    t: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray
    tbv: np.ndarray
    gap: np.ndarray
    bar_ms: int = MINUTE_MS
    cache: dict = field(default_factory=dict, repr=False, compare=False)
    aux: object = field(default=None, repr=False, compare=False)    # auxdata.AuxSnapshot (premium / open interest)

    def __len__(self) -> int:
        return len(self.t)

    @property
    def close_ms(self) -> np.ndarray:
        return self.t + self.bar_ms


_COLS = ("o", "h", "l", "c", "v", "tbv")


class BarSeries:
    """Append-only contiguous 1m grid with gap filling. Thread-safe snapshots for strategy evaluation."""

    def __init__(self, symbol: str, max_bars: int = 90 * 1440):
        self.symbol = symbol
        self.max_bars = max_bars
        self._t: list[int] = []
        self._cols: dict[str, list[float]] = {k: [] for k in _COLS}
        self._gap: list[bool] = []
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._t)

    @property
    def last_open_ms(self) -> int | None:
        return self._t[-1] if self._t else None

    @property
    def last_close(self) -> float | None:
        return self._cols["c"][-1] if self._t else None

    def append(self, t: int, o: float, h: float, l: float, c: float, v: float, tbv: float) -> int:
        """Add one closed minute. Older or duplicate minutes are ignored; holes are gap-filled. Returns bars added."""
        if t % MINUTE_MS:
            raise ValueError("bar open time must be minute-aligned")
        with self._lock:
            added = 0
            if self._t:
                last = self._t[-1]
                if t <= last:
                    return 0
                prev_c = self._cols["c"][-1]
                nxt = last + MINUTE_MS
                while nxt < t:
                    self._push(nxt, prev_c, prev_c, prev_c, prev_c, 0.0, 0.0, True)
                    nxt += MINUTE_MS
                    added += 1
            self._push(t, o, h, l, c, v, tbv, False)
            added += 1
            self._trim()
            return added

    def _push(self, t, o, h, l, c, v, tbv, gap):
        self._t.append(int(t))
        for k, x in zip(_COLS, (o, h, l, c, v, tbv)):
            self._cols[k].append(float(x))
        self._gap.append(bool(gap))

    def _trim(self):
        extra = len(self._t) - self.max_bars
        if extra > 0:
            del self._t[:extra]
            for k in _COLS:
                del self._cols[k][:extra]
            del self._gap[:extra]

    def snapshot(self, last_n: int | None = None) -> Bars:
        with self._lock:
            sl = slice(-last_n, None) if last_n else slice(None)
            arr = {k: np.asarray(v[sl], dtype=np.float64) for k, v in self._cols.items()}
            return Bars(self.symbol, np.asarray(self._t[sl], dtype=np.int64), arr["o"], arr["h"], arr["l"], arr["c"],
                        arr["v"], arr["tbv"], np.asarray(self._gap[sl], dtype=bool))

    def candles(self, tf_minutes: int, limit: int = 300) -> list[dict]:
        """Epoch-aligned OHLCV candles for charts (includes the trailing partial candle if any)."""
        with self._lock:
            n_src = min(len(self._t), limit * tf_minutes + tf_minutes)
            if n_src == 0:
                return []
            t = self._t[-n_src:]
            o, h, l, c, v = (self._cols[k][-n_src:] for k in ("o", "h", "l", "c", "v"))
        P = tf_minutes * MINUTE_MS
        out: list[dict] = []
        for i in range(len(t)):
            start = t[i] // P * P
            if out and out[-1]["time"] == start:
                cur = out[-1]
                cur["high"] = max(cur["high"], h[i])
                cur["low"] = min(cur["low"], l[i])
                cur["close"] = c[i]
                cur["volume"] += v[i]
            else:
                out.append({"time": start, "open": o[i], "high": h[i], "low": l[i], "close": c[i], "volume": v[i]})
        return out[-limit:]
