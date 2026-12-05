"""aapl_lux_eq_omni (AAPLUSDT Wave 2) signal rules, verbatim from the research note."""
from __future__ import annotations

import numpy as np  # noqa: F401

from backend.app.strategies.eq_lux.lib import (  # noqa: F401
    Signals, _aux_bundle, _base, _tf_w2, _w2_gates,
)


AAPL_OMNI_SETUPS = [
    "w2a_cci_15_nyam",
    "w2a_cci_10_nyam",
    "w2a_z20_15_nyam",
    "w2a_z20_10_nyam",
    "w2a_r6_30_vol",
    "w2a_r6_15_nyam",
    "w2a_r6_10_nyam",
    "w2a_r3_30_eu",
    "w2a_r3_15_nyam",
    "w2a_r2_45_eu",
    "w2a_r2_20_nyam",
    "w2a_r2_15_nyam",
    "w2a_vwz_15_nyam",
    "w2a_dlt_15_nyam",
    "w2a_prem_15_eu",
    "w2a_ny0700_up",
]


def build_signals(bars, setup: str) -> Signals:
    """Build causal pure-taker Signals for AAPLUSDT Wave 2 setups."""
    b = _base(bars)
    v = b["valid"]
    atr1h = b["atr1h"]
    g = _w2_gates(bars)
    eu, ny_am, vol_ok = g["eu_us"], g["ny_am"], g["vol_ok"]
    up50 = b["up50"]

    if setup == "w2a_cci_15_nyam":
        t = _tf_w2(bars, 15)
        return Signals(long_entry=t["oc"] & ny_am & (t["cci"] < -120) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w2a_cci_10_nyam":
        t = _tf_w2(bars, 10)
        return Signals(long_entry=t["oc"] & ny_am & (t["cci"] < -130) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=10 * 60, target_taker=True)
    if setup == "w2a_z20_15_nyam":
        t = _tf_w2(bars, 15)
        return Signals(long_entry=t["oc"] & ny_am & (t["z20"] < -1.4) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w2a_z20_10_nyam":
        t = _tf_w2(bars, 10)
        return Signals(long_entry=t["oc"] & ny_am & (t["z20"] < -1.5) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=10 * 60, target_taker=True)
    if setup == "w2a_r6_30_vol":
        t = _tf_w2(bars, 30)
        return Signals(long_entry=t["oc"] & vol_ok & (t["r6"] < 35) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "w2a_r6_15_nyam":
        t = _tf_w2(bars, 15)
        return Signals(long_entry=t["oc"] & ny_am & (t["r6"] < 35) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w2a_r6_10_nyam":
        t = _tf_w2(bars, 10)
        return Signals(long_entry=t["oc"] & ny_am & (t["r6"] < 34) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=10 * 60, target_taker=True)
    if setup == "w2a_r3_30_eu":
        t = _tf_w2(bars, 30)
        return Signals(long_entry=t["oc"] & eu & (t["r3"] < 20) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "w2a_r3_15_nyam":
        t = _tf_w2(bars, 15)
        return Signals(long_entry=t["oc"] & ny_am & (t["r3"] < 20) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w2a_r2_45_eu":
        t = _tf_w2(bars, 45)
        return Signals(long_entry=t["oc"] & eu & (t["r2"] < 12) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=24 * 60, target_taker=True)
    if setup == "w2a_r2_20_nyam":
        t = _tf_w2(bars, 20)
        return Signals(long_entry=t["oc"] & ny_am & (t["r2"] < 15) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w2a_r2_15_nyam":
        t = _tf_w2(bars, 15)
        return Signals(long_entry=t["oc"] & ny_am & (t["r2"] < 15) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w2a_vwz_15_nyam":
        t = _tf_w2(bars, 15)
        return Signals(long_entry=t["oc"] & ny_am & (b["vwz"] < -1.2) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w2a_dlt_15_nyam":
        t = _tf_w2(bars, 15)
        return Signals(long_entry=t["oc"] & ny_am & (t["dr"] < -0.40) & (t["r6"] < 42) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w2a_prem_15_eu":
        t = _tf_w2(bars, 15)
        ax = _aux_bundle(bars)
        return Signals(long_entry=t["oc"] & eu & (ax["prem"] < -4.0) & (t["r6"] < 48) & up50 & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w2a_ny0700_up":
        return Signals(long_entry=b["is_wd"] & (b["ny_min"] == 7 * 60) & up50 & v,
                       stop_dist=b["stop_w"], max_hold=4 * 60, target_taker=True)

    raise ValueError(f"Unknown setup: {setup!r}")
