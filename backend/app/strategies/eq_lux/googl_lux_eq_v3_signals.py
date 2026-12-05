"""googl_lux_eq_v3 (GOOGLUSDT Wave 3) signal rules, verbatim from the research note."""
from __future__ import annotations

import numpy as np  # noqa: F401

from backend.app.strategies.eq_lux.lib import (  # noqa: F401
    Signals, _aux_bundle, _base, _tf_w2, _w2_gates, _w3_googl_gates,
)


GOOGL_W3_SETUPS = [
    "w3g_bi_cci_45_vol",
    "w3g_bi_cci_30_vol",
    "w3g_bi_mfi_45_vol",
    "w3g_bi_mfi_30_vol",
    "w3g_bi_z20_45_vol",
    "w3g_s_cci30_pm",
    "w3g_s_vwz15_pm",
    "w3g_s_vwz20_pm",
    "w3g_s_r6_30_pm",
    "w3g_s_z20_30_pm",
    "w3g_s_kc_30_pm",
    "w3g_s_kc_15_pm",
    "w3g_ny0900_up",
    "w3g_oi2h_30",
]


def build_signals(bars, setup: str) -> Signals:
    """Build causal pure-taker Signals for GOOGLUSDT Wave 3 setups."""
    b = _base(bars)
    v = b["valid"]
    atr1h = b["atr1h"]
    g = _w2_gates(bars)
    w3 = _w3_googl_gates(bars)
    vol_ok = g["vol_ok"]
    ny_pm, no_surge = w3["ny_pm"], w3["no_surge"]
    up50, up100, dn100 = b["up50"], b["up100"], b["dn100"]
    zeros = np.zeros(len(bars), dtype=bool)

    if setup == "w3g_bi_cci_45_vol":
        t = _tf_w2(bars, 45)
        return Signals(long_entry=t["oc"] & vol_ok & (t["cci"] < -150) & up100 & v,
                       short_entry=t["oc"] & vol_ok & (t["cci"] > 150) & dn100 & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "w3g_bi_cci_30_vol":
        t = _tf_w2(bars, 30)
        return Signals(long_entry=t["oc"] & vol_ok & (t["cci"] < -150) & up100 & v,
                       short_entry=t["oc"] & vol_ok & (t["cci"] > 150) & dn100 & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "w3g_bi_mfi_45_vol":
        t = _tf_w2(bars, 45)
        return Signals(long_entry=t["oc"] & vol_ok & (t["mfi"] < 20) & up100 & v,
                       short_entry=t["oc"] & vol_ok & (t["mfi"] > 80) & dn100 & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "w3g_bi_mfi_30_vol":
        t = _tf_w2(bars, 30)
        return Signals(long_entry=t["oc"] & vol_ok & (t["mfi"] < 20) & up100 & v,
                       short_entry=t["oc"] & vol_ok & (t["mfi"] > 80) & dn100 & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "w3g_bi_z20_45_vol":
        t = _tf_w2(bars, 45)
        return Signals(long_entry=t["oc"] & vol_ok & (t["z20"] < -1.5) & up100 & v,
                       short_entry=t["oc"] & vol_ok & (t["z20"] > 1.5) & dn100 & v,
                       stop_dist=b["stop_cat"], target_dist=3.5 * atr1h, max_hold=18 * 60, target_taker=True)
    if setup == "w3g_s_cci30_pm":
        t = _tf_w2(bars, 30)
        return Signals(long_entry=zeros,
                       short_entry=t["oc"] & ny_pm & (t["cci"] > 130) & no_surge & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w3g_s_vwz15_pm":
        t = _tf_w2(bars, 15)
        return Signals(long_entry=zeros,
                       short_entry=t["oc"] & ny_pm & (b["vwz"] > 1.5) & no_surge & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w3g_s_vwz20_pm":
        t = _tf_w2(bars, 20)
        return Signals(long_entry=zeros,
                       short_entry=t["oc"] & ny_pm & (b["vwz"] > 1.5) & no_surge & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w3g_s_r6_30_pm":
        t = _tf_w2(bars, 30)
        return Signals(long_entry=zeros,
                       short_entry=t["oc"] & ny_pm & (t["r6"] > 72) & no_surge & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w3g_s_z20_30_pm":
        t = _tf_w2(bars, 30)
        return Signals(long_entry=zeros,
                       short_entry=t["oc"] & ny_pm & (t["z20"] > 1.5) & no_surge & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w3g_s_kc_30_pm":
        t = _tf_w2(bars, 30)
        return Signals(long_entry=zeros,
                       short_entry=t["oc"] & ny_pm & (bars.c > t["kc_hi"]) & no_surge & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w3g_s_kc_15_pm":
        t = _tf_w2(bars, 15)
        return Signals(long_entry=zeros,
                       short_entry=t["oc"] & ny_pm & (bars.c > t["kc_hi"]) & no_surge & v,
                       stop_dist=b["stop_cat"], target_dist=3.0 * atr1h, max_hold=12 * 60, target_taker=True)
    if setup == "w3g_ny0900_up":
        return Signals(long_entry=b["is_wd"] & (b["ny_min"] == 9 * 60) & up50 & v,
                       stop_dist=b["stop_w"], max_hold=4 * 60, target_taker=True)
    if setup == "w3g_oi2h_30":
        t = _tf_w2(bars, 30)
        ax = _aux_bundle(bars)
        return Signals(long_entry=t["oc"] & (ax["doi120"] < -0.015) & (bars.c < t["o"]) & v,
                       stop_dist=b["stop_cat"], max_hold=16 * 60, target_taker=True)

    raise ValueError(f"Unknown setup: {setup!r}")
