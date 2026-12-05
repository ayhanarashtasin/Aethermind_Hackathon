"""Strategy decision contract (the subset of lab.strategy.base.Signals the approved strategies use).

An entry flagged at bar i is decided at that bar's close and executes after it. Distances are price distances from the
entry fill; None/NaN/non-positive means "none".
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Signals:
    long_entry: np.ndarray
    short_entry: np.ndarray | None = None
    stop_dist: np.ndarray | float | None = None
    target_dist: np.ndarray | float | None = None
    max_hold: int = 240                         # minutes (1m bars)
    exit_long: np.ndarray | None = None
    exit_short: np.ndarray | None = None
    target_taker: bool = False

    def at(self, i: int) -> dict:
        """Decision at bar i: side (+1/-1/0), distances, and exit flags."""
        def val(x):
            if x is None:
                return float("nan")
            a = np.asarray(x, dtype=np.float64)
            v = float(a) if a.ndim == 0 else float(a[i])
            return v if np.isfinite(v) and v > 0 else float("nan")

        long_e = bool(np.asarray(self.long_entry, bool)[i])
        short_e = bool(np.asarray(self.short_entry, bool)[i]) if self.short_entry is not None else False
        side = 1 if long_e and not short_e else (-1 if short_e and not long_e else 0)
        return {
            "side": side,
            "stop_dist": val(self.stop_dist),
            "target_dist": val(self.target_dist),
            "max_hold": int(self.max_hold),
            "exit_long": bool(np.asarray(self.exit_long, bool)[i]) if self.exit_long is not None else False,
            "exit_short": bool(np.asarray(self.exit_short, bool)[i]) if self.exit_short is not None else False,
            "target_taker": bool(self.target_taker),
        }
