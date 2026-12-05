"""Unit tests for the shared core and both execution policies (no network)."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from backend.app.core.bars import BarSeries
from backend.app.core.execution.contract import Contract
from backend.app.core.execution.policies.base import Costs, PolicyContext
from backend.app.core.execution.policies.maker_first import MakerFirstPolicy
from backend.app.core.execution.policies.taker_sleeves import SleeveConfig, TakerSleevesPolicy
from backend.app.core.execution.wallet import Wallet
from backend.app.core.nyclock import ny_clock
from backend.app.core.store import Store

MIN = 60_000
HOUR = 3_600_000


# --- NY clock -------------------------------------------------------------------------------------------------------
def _ny_clock_2026_hardcoded(t):
    """The research implementation (exact 2026 US DST window)."""
    start, end = 1772953200000, 1793512800000
    t = np.asarray(t, dtype=np.int64)
    is_edt = (t >= start) & (t < end)
    ny_ms = t + np.where(is_edt, -4 * HOUR, -5 * HOUR)
    ny_day = ny_ms // 86_400_000
    return (ny_day + 3) % 7 < 5, ((ny_ms % 86_400_000) // MIN).astype(np.int32)


def test_nyclock_matches_research_rule_for_all_2026_minutes():
    a = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    b = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    t = np.arange(a, b, MIN, dtype=np.int64)
    wd1, m1 = ny_clock(t)
    wd2, m2 = _ny_clock_2026_hardcoded(t)
    assert np.array_equal(wd1, wd2) and np.array_equal(m1, m2)


# --- bars -----------------------------------------------------------------------------------------------------------
def test_barseries_fills_gaps_flat_and_ignores_duplicates():
    s = BarSeries("X")
    s.append(0, 1, 2, 0.5, 1.5, 10, 4)
    s.append(3 * MIN, 2, 3, 1, 2.5, 5, 1)
    assert s.append(3 * MIN, 9, 9, 9, 9, 9, 9) == 0
    b = s.snapshot()
    assert list(b.t) == [0, MIN, 2 * MIN, 3 * MIN]
    assert list(b.gap) == [False, True, True, False]
    assert b.c[1] == b.o[1] == b.h[1] == b.l[1] == 1.5 and b.v[1] == 0
    assert list(b.close_ms) == [MIN, 2 * MIN, 3 * MIN, 4 * MIN]


# --- policy fixtures ------------------------------------------------------------------------------------------------
class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def _ctx(tmp_path, market, clock, tick=0.01, step=0.01):
    c = Contract("TEST", tick, step, step, 1e6, 5.0)
    return PolicyContext("s1", "S1", "TEST", c, Store(tmp_path / "t.sqlite3"), market, clock, Costs())


def _market(bid, ask, clock):
    return SimpleNamespace(bid=bid, ask=ask, quote_recv_ms=clock(), last_px=(bid + ask) / 2, mark=(bid + ask) / 2)


def _decision(close_ms, side, stop=None, target=None, hold=60, exit_long=False):
    return {"bar_open_ms": close_ms - MIN, "bar_close_ms": close_ms, "close": 100.0, "available_ms": close_ms,
            "sleeves": {"a": {"side": side, "stop_dist": stop or float("nan"), "target_dist": target or float("nan"),
                              "max_hold": hold, "exit_long": exit_long, "exit_short": False, "target_taker": True}}}


# --- TakerSleeves ---------------------------------------------------------------------------------------------------
def test_taker_sleeves_entry_size_target_and_cooldown(tmp_path):
    clock = Clock(10 * MIN)
    mkt = _market(99.99, 100.01, clock)
    pol = TakerSleevesPolicy(_ctx(tmp_path, mkt, clock), Wallet.new(10_000),
                             SleeveConfig(setups=["a", "b"], selected=[0, 1], fraction=3.0, max_leverage=3.5,
                                          cooldown_bars_after_stop=60))
    pol.on_decision(_decision(10 * MIN, 1, stop=2.0, target=1.0))
    assert not pol.slots                      # latency not yet elapsed
    clock.t += 150
    pol.on_timer(clock.t)
    s = pol.slots["a"]
    px = 100.01 * (1 + 0.00005)
    assert s.entry_px == pytest.approx(px)
    assert s.qty == pytest.approx(np.floor(1.5 * 10_000 / px / 0.01) * 0.01)    # share = 3.0 / 2 sleeves
    assert s.stop == pytest.approx(round(px - 2.0, 2)) and s.target == pytest.approx(round(px + 1.0, 2))
    # busy sleeve skips a new signal
    pol.on_decision(_decision(11 * MIN, 1, stop=2.0, target=1.0))
    assert len(pol.slots) == 1 and not pol.pending
    # stop-out then same-direction cooldown
    clock.t = 12 * MIN
    pol.on_trade(s.stop - 0.01, 1, True, clock.t)
    assert "a" not in pol.slots
    assert pol.ctx.store.trades("s1")[0]["exit_reason"] == "STOP"
    pol.on_decision(_decision(13 * MIN, 1, stop=2.0, target=1.0))
    assert not pol.pending                    # within 60 bars of the stop
    pol.on_decision(_decision(13 * MIN, -1, stop=2.0, target=1.0))
    assert "a" in pol.pending                 # other direction allowed


def test_taker_sleeves_time_exit_and_signal_exit(tmp_path):
    clock = Clock(10 * MIN)
    mkt = _market(99.99, 100.01, clock)
    pol = TakerSleevesPolicy(_ctx(tmp_path, mkt, clock), Wallet.new(10_000),
                             SleeveConfig(setups=["a"], selected=[0], fraction=1.0, max_leverage=3.0))
    pol.on_decision(_decision(10 * MIN, 1, hold=5))
    clock.t += 150
    pol.on_timer(clock.t)
    assert pol.slots["a"].expires_ms == 10 * MIN + 5 * MIN + 150
    clock.t = 15 * MIN + 149
    pol.on_timer(clock.t)
    assert "a" in pol.slots
    clock.t = 15 * MIN + 150
    pol.on_timer(clock.t)
    assert "a" not in pol.slots and pol.ctx.store.trades("s1")[0]["exit_reason"] == "TIME"
    # signal exit
    pol.on_decision(_decision(20 * MIN, 1, hold=600))
    clock.t = 20 * MIN + 150
    pol.on_timer(clock.t)
    pol.on_decision(_decision(21 * MIN, 0, exit_long=True))
    clock.t = 21 * MIN + 150
    pol.on_timer(clock.t)
    assert "a" not in pol.slots
    assert pol.ctx.store.trades("s1")[0]["exit_reason"] == "SIGNAL"


# --- MakerFirst -----------------------------------------------------------------------------------------------------
def test_maker_first_touch_does_not_fill_through_does(tmp_path):
    clock = Clock(100 * MIN)
    mkt = _market(3790.00, 3790.01, clock)
    pol = MakerFirstPolicy(_ctx(tmp_path, mkt, clock, step=0.001), Wallet.new(1_000))
    pol.on_decision({"signal_close_ms": 100 * MIN, "side": 1, "tag": "IM8", "reference": 3780.0, "U": 5.0,
                     "available_ms": 100 * MIN + 30, "close": 3790.0})
    clock.t = 100 * MIN + 180
    mkt.quote_recv_ms = clock.t
    pol.on_timer(clock.t)
    o = pol.slot.order
    assert o.submitted and o.limit_px == 3790.00 and o.submit_ms == 100 * MIN + 180
    pol.on_trade(3790.00, 1, True, clock.t + 10)          # touch: no fill
    assert pol.slot.phase == "ENTRY_WORKING"
    pol.on_trade(3789.99, 1, True, clock.t + 20)          # one tick through: fill at the limit
    s = pol.slot
    assert s.phase == "OPEN" and s.entry_px == 3790.00 and s.entry_liq == "MAKER"
    assert s.qty == pytest.approx(np.floor(2 * 1000 / (3790.0 * (1 + 2 * 0.0002)) / 0.001) * 0.001)
    assert s.exit_eligible_ms == 100 * MIN + 8 * HOUR + 150
    # a new signal while occupied is skipped
    pol.on_decision({"signal_close_ms": 105 * MIN, "side": -1, "tag": "IM8", "reference": 1.0, "U": 1.0,
                     "available_ms": 105 * MIN, "close": 3790.0})
    assert pol.slot.signal_close_ms == 100 * MIN


def test_maker_first_market_fallback_and_late_decision(tmp_path):
    clock = Clock(100 * MIN)
    mkt = _market(3790.00, 3790.01, clock)
    pol = MakerFirstPolicy(_ctx(tmp_path, mkt, clock, step=0.001), Wallet.new(1_000))
    # a decision available >= 1 minute after the signal close is skipped
    pol.on_decision({"signal_close_ms": 100 * MIN, "side": 1, "tag": "IM8", "reference": 1.0, "U": 1.0,
                     "available_ms": 101 * MIN, "close": 3790.0})
    assert pol.slot is None
    pol.on_decision({"signal_close_ms": 100 * MIN, "side": -1, "tag": "WKS", "reference": 3800.0, "U": 1.0,
                     "available_ms": 100 * MIN, "close": 3790.0})
    clock.t = 100 * MIN + 150
    mkt.quote_recv_ms = clock.t
    pol.on_timer(clock.t)
    assert pol.slot.order.limit_px == 3790.01                 # sell at the ask
    clock.t = 105 * MIN + 150                                  # deadline reached, no fill
    mkt.bid, mkt.ask, mkt.quote_recv_ms = 3789.50, 3789.51, clock.t
    pol.on_trade(3789.50, 1, True, clock.t + 5)
    s = pol.slot
    assert s.phase == "OPEN" and s.entry_liq == "TAKER"
    assert s.entry_px == pytest.approx(3789.50 * (1 - 0.0001))  # fresh bid - 1 bp
    # funding inside (entry, exit] is charged: short pays when rate < 0
    pol.on_funding(-0.0001, 3789.0, clock.t + HOUR)
    assert s.funding == pytest.approx(-(-1) * s.qty * 3789.0 * -0.0001)
    # timed exit at signal close + 8h + 150ms, maker attempt then fill
    clock.t = 100 * MIN + 8 * HOUR + 150
    mkt.quote_recv_ms = clock.t
    pol.on_timer(clock.t)
    assert pol.slot.phase == "EXIT_WORKING" and pol.slot.order.limit_px == 3789.50   # buy back at the bid
    pol.on_trade(3789.49, 1, False, clock.t + 50)
    assert pol.slot is None
    t = pol.ctx.store.trades("s1")[0]
    assert t["side"] == "SHORT" and t["exit_px"] == 3789.50


# --- analytics period buckets ---------------------------------------------------------------------------------------
def test_period_buckets_utc():
    from backend.app.core.analytics import next_period, period_label, period_start
    ms = int(datetime(2026, 12, 5, 18, 30, tzinfo=timezone.utc).timestamp() * 1000)    # Saturday
    assert period_label(period_start(ms, "day"), "day") == "2026-12-05"
    wk = period_start(ms, "week")
    assert wk == datetime(2026, 11, 30, tzinfo=timezone.utc) and period_label(wk, "week") == "2026-W49"
    assert period_label(period_start(ms, "month"), "month") == "2026-12"
    assert next_period(period_start(ms, "month"), "month") == datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert period_label(period_start(ms, "year"), "year") == "2026"
