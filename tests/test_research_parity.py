"""Parity check: the live signal code, run on the research 1m bars, must explain the research OOS entries.

For every OOS trade in BacktestPipeline/backtests/<run>/trades.csv, the decision bar (decision_bar_close_utc) must carry
an entry signal on the same side from at least one sleeve chosen for that walk-forward fold. Data stops strictly
before 2026-10-27 00:00 UTC, so the sealed holdout (2026-10-28 .. 2026-12-04) is never read.

Skipped automatically when the research data folder is not available.
"""
from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

PIPE = Path(os.environ.get("BACKTEST_PIPELINE", "E:/EC/BacktestPipeline"))
SEAL_START_MS = int(datetime(2026, 10, 27, tzinfo=timezone.utc).timestamp() * 1000)

pytestmark = pytest.mark.skipif(not (PIPE / "lab_cache").exists(), reason="research data not available")


def _ms(s: str) -> int:
    s = s.replace("Z", "+00:00")
    if len(s) == 16:
        s += ":00+00:00"
    return int(datetime.fromisoformat(s).astimezone(timezone.utc).timestamp() * 1000)


def _bars(symbol: str, with_premium: bool, with_oi: bool):
    import polars as pl
    from backend.app.core.auxdata import AuxSeries
    from backend.app.core.bars import BarSeries

    path = next((PIPE / "lab_cache" / symbol).glob("bars_1m_from_ticks_*.parquet"))
    df = pl.read_parquet(path).filter(pl.col("open_time") < SEAL_START_MS).sort("open_time")
    s = BarSeries(symbol, max_bars=10**7)
    for row in df.iter_rows(named=True):
        s.append(int(row["open_time"]), row["open"], row["high"], row["low"], row["close"], row["volume"],
                 row["taker_buy_base_volume"])
    bars = s.snapshot()
    aux = AuxSeries()
    d = PIPE / "data" / f"{symbol}_USDM_DATA"
    if with_premium:
        p = pl.read_parquet(d / "mark_index" / f"{symbol}_premiumIndex_1m.parquet", columns=["open_time", "close"])
        p = p.filter(pl.col("open_time") < SEAL_START_MS)
        aux.add_premium(list(zip(p["open_time"].to_list(), p["close"].to_list())))
    if with_oi:
        m = pl.read_parquet(d / "metrics" / f"{symbol}_metrics.parquet", columns=["create_time", "sum_open_interest"])
        m = m.filter(pl.col("create_time") < SEAL_START_MS)
        aux.add_oi(list(zip(m["create_time"].to_list(), m["sum_open_interest"].to_list())))
    bars.aux = aux.snapshot()
    return bars


def _folds(run: Path):
    with open(run / "split_metrics.csv", newline="") as fh:
        return [(_ms(r["test_start"]), _ms(r["test_end"]) + 60_000, json.loads(r["chosen_variants"]))
                for r in csv.DictReader(fh)]


def _check(run_name: str, symbol: str, setups, build, premium=False, oi=False, min_match=0.97):
    run = PIPE / "backtests" / run_name
    bars = _bars(symbol, premium, oi)
    t0 = int(bars.t[0])
    sig_cache: dict[int, np.ndarray] = {}

    def side_arr(i: int) -> np.ndarray:
        if i not in sig_cache:
            s = build(bars, setups[i])
            long_e = np.asarray(s.long_entry, bool)
            short_e = np.zeros(len(bars), bool) if s.short_entry is None else np.asarray(s.short_entry, bool)
            sig_cache[i] = np.where(long_e & ~short_e, 1, np.where(short_e & ~long_e, -1, 0))
        return sig_cache[i]

    folds = _folds(run)
    total = matched = 0
    misses = []
    with open(run / "trades.csv", newline="") as fh:
        for tr in csv.DictReader(fh):
            close_ms = _ms(tr["decision_bar_close_utc"]) + 1
            idx = (close_ms - 60_000 - t0) // 60_000
            side = 1 if tr["side"] == "LONG" else -1
            fold = next((f for f in folds if f[0] <= close_ms - 60_000 < f[1]), None)
            if fold is None or not 0 <= idx < len(bars):
                continue
            total += 1
            if any(side_arr(i)[idx] == side for i in fold[2]):
                matched += 1
            else:
                misses.append(tr["decision_bar_close_utc"])
    assert total > 0
    rate = matched / total
    print(f"{run_name}: {matched}/{total} research entries reproduced ({rate:.1%}); first misses: {misses[:5]}")
    assert rate >= min_match, f"only {rate:.1%} of research entries reproduced; misses {misses[:10]}"


def test_aapl_omni_parity():
    from backend.app.strategies.eq_lux import aapl_lux_eq_omni_signals as S
    _check("20261205_aapl_lux_eq_omni_fda92b7e", "AAPLUSDT", S.AAPL_OMNI_SETUPS, S.build_signals, premium=True)


def test_aapl_mr_parity():
    from backend.app.strategies.eq_lux import aapl_lux_eq_mr_signals as S
    _check("20261204_aapl_lux_eq_mr_651cdc30", "AAPLUSDT", S.FAMILY_MR_SETUPS, S.build_signals)


def test_googl_v3_parity():
    from backend.app.strategies.eq_lux import googl_lux_eq_v3_signals as S
    _check("20261205_googl_lux_eq_v3_f03d3936", "GOOGLUSDT", S.GOOGL_W3_SETUPS, S.build_signals, oi=True)


# --- the live engine evaluates a sliding window (plugin.history_minutes), not full history ---------------------------
def _window_check(run_name, symbol, setups, build, premium=False, oi=False, window=30 * 1440, samples=60):
    from backend.app.core.bars import Bars

    run = PIPE / "backtests" / run_name
    full = _bars(symbol, premium, oi)
    t0 = int(full.t[0])
    folds = _folds(run)
    with open(run / "trades.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    rng = np.random.default_rng(7)
    pick = rng.choice(len(rows), size=min(samples, len(rows)), replace=False)
    checked = matched = 0
    misses = []
    for k in sorted(pick):
        tr = rows[k]
        close_ms = _ms(tr["decision_bar_close_utc"]) + 1
        idx = (close_ms - 60_000 - t0) // 60_000
        fold = next((f for f in folds if f[0] <= close_ms - 60_000 < f[1]), None)
        if fold is None or idx + 1 < window:
            continue
        a, b = idx + 1 - window, idx + 1
        w = Bars(symbol, full.t[a:b], full.o[a:b], full.h[a:b], full.l[a:b], full.c[a:b], full.v[a:b], full.tbv[a:b],
                 full.gap[a:b])
        w.aux = full.aux
        side = 1 if tr["side"] == "LONG" else -1
        checked += 1
        if any(build(w, setups[i]).at(len(w) - 1)["side"] == side for i in fold[2]):
            matched += 1
        else:
            misses.append(tr["decision_bar_close_utc"])
    print(f"{run_name} [{window // 1440}d window]: {matched}/{checked} sampled entries reproduced; misses {misses[:5]}")
    assert checked > 0 and matched == checked, f"sliding window misses: {misses}"


def test_aapl_omni_window():
    from backend.app.strategies.eq_lux import aapl_lux_eq_omni_signals as S
    _window_check("20261205_aapl_lux_eq_omni_fda92b7e", "AAPLUSDT", S.AAPL_OMNI_SETUPS, S.build_signals, premium=True)


def test_aapl_mr_window():
    from backend.app.strategies.eq_lux import aapl_lux_eq_mr_signals as S
    _window_check("20261204_aapl_lux_eq_mr_651cdc30", "AAPLUSDT", S.FAMILY_MR_SETUPS, S.build_signals)


def test_googl_v3_window():
    from backend.app.strategies.eq_lux import googl_lux_eq_v3_signals as S
    _window_check("20261205_googl_lux_eq_v3_f03d3936", "GOOGLUSDT", S.GOOGL_W3_SETUPS, S.build_signals, oi=True)
