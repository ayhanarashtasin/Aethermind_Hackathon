"""aapl_lux_eq_mr (AAPLUSDT Wave 1 Family A) signal rules, verbatim from the research note."""
from __future__ import annotations

import numpy as np  # noqa: F401

from backend.app.strategies.eq_lux.lib import (  # noqa: F401
    Signals, _base, _tf,
)


FAMILY_MR_SETUPS = [
    "mr_r6_30_up50",
    "mr_z20_20_up50",
    "mr_z20_30_up100",
    "mr_z20_45_up100",
    "mr_r2_30_act",
    "mr_r2_45_up50",
    "mr_r2_60_up50_ex",
    "mr_r3_30_up50_ex",
    "mr_kc_30_up100_ex",
    "mr_asf_60_up200_ex",
]


def build_signals(bars, setup: str) -> Signals:
    """Build causal pure-taker Signals for AAPLUSDT Wave 1 Family A MR setups."""
    b = _base(bars)
    v = b["valid"]
    atr1h = b["atr1h"]

    if setup == "mr_r6_30_up50":
        t = _tf(bars, 30)
        return Signals(long_entry=t["oc"] & (t["r6"] < 35) & b["up50"] & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "mr_z20_20_up50":
        t = _tf(bars, 20)
        return Signals(long_entry=t["oc"] & (t["z20"] < -1.5) & b["up50"] & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "mr_z20_30_up100":
        t = _tf(bars, 30)
        return Signals(long_entry=t["oc"] & (t["z20"] < -1.5) & b["up100"] & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "mr_z20_45_up100":
        t = _tf(bars, 45)
        return Signals(long_entry=t["oc"] & (t["z20"] < -1.5) & b["up100"] & v,
                       exit_long=t["oc"] & (t["z20"] > 0.2), stop_dist=b["stop_cat"], max_hold=24 * 60, target_taker=True)
    if setup == "mr_r2_30_act":
        t = _tf(bars, 30)
        return Signals(long_entry=t["oc"] & b["act_euus"] & (t["r2"] < 15) & b["up50"] & v,
                       stop_dist=b["stop_w"], target_dist=3.0 * atr1h, max_hold=16 * 60, target_taker=True)
    if setup == "mr_r2_45_up50":
        t = _tf(bars, 45)
        return Signals(long_entry=t["oc"] & (t["r2"] < 10) & b["up50"] & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=24 * 60, target_taker=True)
    if setup == "mr_r2_60_up50_ex":
        t = _tf(bars, 60)
        return Signals(long_entry=t["oc"] & (t["r2"] < 12) & b["up50"] & v,
                       exit_long=t["oc"] & (t["r2"] > 75), stop_dist=b["stop_cat"], max_hold=36 * 60, target_taker=True)
    if setup == "mr_r3_30_up50_ex":
        t = _tf(bars, 30)
        return Signals(long_entry=t["oc"] & (t["r3"] < 20) & b["up50"] & v,
                       exit_long=t["oc"] & (t["r3"] > 80), stop_dist=b["stop_cat"], max_hold=24 * 60, target_taker=True)
    if setup == "mr_kc_30_up100_ex":
        t = _tf(bars, 30)
        return Signals(long_entry=t["oc"] & (bars.c < t["kc_lo"]) & b["up100"] & v,
                       exit_long=t["oc"] & (bars.c > t["ema20"]), stop_dist=b["stop_cat"], max_hold=24 * 60, target_taker=True)
    if setup == "mr_asf_60_up200_ex":
        t = _tf(bars, 60)
        return Signals(long_entry=t["oc"] & (t["r2"] < 15) & (bars.c > t["asf"]) & b["up200"] & v,
                       exit_long=t["oc"] & (t["r2"] > 75), stop_dist=b["stop_cat"], max_hold=36 * 60, target_taker=True)

    raise ValueError(f"Unknown setup: {setup!r}")
