"""XAU IM8W (XAUUSDT): frozen written IM8/WKS rules on causal closed 5m bars, New York calendar.

`compute_signals` below is the user-supplied rule code, verbatim. The plug-in builds contiguous epoch-aligned 5m bars
from the live 1m grid (gaps forward-filled flat, because compute_signals refuses non-contiguous input) and acts on the
last row whenever a 5m bar closes. Execution: MakerFirst policy (see core/execution/policies/maker_first.py).
"""
from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from backend.app.core.bars import Bars
from backend.app.core.execution.policies.base import PolicyContext
from backend.app.core.execution.policies.maker_first import MakerFirstConfig, MakerFirstPolicy
from backend.app.core.execution.wallet import Wallet
from backend.app.core.plugin import StrategyPlugin, register

MIN, M5, HOUR, DAY = 60_000, 300_000, 3_600_000, 86_400_000
HOLD, WAIT, LATENCY = 8 * HOUR, 5 * MIN, 150
NY = ZoneInfo("America/New_York")


# ---------------------------------------------------------------------------------------------------------------
# Verbatim rule code (do not edit)
# ---------------------------------------------------------------------------------------------------------------
def compute_signals(bars):
    bars = bars.reset_index(drop=True)
    t = bars.open_time.to_numpy(np.int64)
    if not len(t) or (t % M5).any() or not np.all(np.diff(t) == M5):
        raise ValueError("IM8W requires contiguous unique completed 5m candles")
    # Only fully completed, UTC-aligned hours. Mean-seeded Wilder ATR14.
    g = bars.groupby(bars.open_time // HOUR * HOUR, sort=True)
    h = g.agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    h = h[g.size() == 12].reset_index()
    atr = np.full(len(h), np.nan)
    if len(h):
        previous = np.r_[h.close.iloc[0], h.close.to_numpy()[:-1]]
        tr = np.maximum(h.high - h.low, np.maximum(abs(h.high - previous), abs(h.low - previous))).to_numpy()
        if len(h) >= 14:
            atr[13] = tr[:14].mean()
            for i in range(14, len(h)):
                atr[i] = atr[i - 1] + (tr[i] - atr[i - 1]) / 14
        ix = np.searchsorted(h.open_time.to_numpy() + HOUR, t + M5, side="right") - 1
        unit = np.where(ix >= 0, atr[ix.clip(0)], np.nan)
    else:
        unit = np.full(len(t), np.nan)
    local_open = pd.to_datetime(t, unit="ms", utc=True).tz_convert(NY)
    local_close = pd.to_datetime(t + M5, unit="ms", utc=True).tz_convert(NY)
    evening, friday = {}, {}
    sides, tags, references = [], [], []
    for i, (op, cl) in enumerate(zip(local_open, local_close)):
        if op.hour >= 18:
            evening.setdefault(op.date(), float(bars.open.iloc[i]))
        if cl.weekday() == 4 and (cl.hour, cl.minute) == (17, 0):
            friday[cl.date()] = float(bars.close.iloc[i])
        side, tag, ref = 0, "", np.nan
        if cl.weekday() < 5 and (cl.hour, cl.minute) == (8, 0):
            ref = evening.get(cl.date() - timedelta(days=1), np.nan)
            if np.isfinite(ref):
                side = int(bars.close.iloc[i] > ref) - int(bars.close.iloc[i] < ref)
                tag = "IM8"
        elif cl.weekday() == 6 and (cl.hour, cl.minute) == (18, 5):
            ref = friday.get(cl.date() - timedelta(days=2), np.nan)
            if np.isfinite(ref):
                side, tag = (-1 if bars.close.iloc[i] < ref else 0), "WKS"
        sides.append(side if np.isfinite(unit[i]) and unit[i] > 0 else 0)
        tags.append(tag)
        references.append(ref)
    return pd.DataFrame(dict(close_time=t + M5, close=bars.close.to_numpy(), U=unit,
                             side=sides, reference=references, tag=tags))


class XAUIM8W5M:
    timeframe = "5m"
    compute_signals = staticmethod(compute_signals)


# ---------------------------------------------------------------------------------------------------------------
# Plug-in
# ---------------------------------------------------------------------------------------------------------------
def to_5m(bars: Bars) -> pd.DataFrame:
    """Complete epoch-aligned 5m candles from a contiguous 1m grid (a leading partial group is dropped)."""
    df = pd.DataFrame({"t": bars.t, "o": bars.o, "h": bars.h, "l": bars.l, "c": bars.c})
    df["p"] = df.t // M5 * M5
    g = df.groupby("p", sort=True)
    out = g.agg(open=("o", "first"), high=("h", "max"), low=("l", "min"), close=("c", "last"), n=("t", "size"))
    out = out[out.n == 5].drop(columns="n").reset_index().rename(columns={"p": "open_time"})
    if len(out) > 1:   # keep only the trailing contiguous run
        brk = np.flatnonzero(np.diff(out.open_time.to_numpy()) != M5)
        if len(brk):
            out = out.iloc[brk[-1] + 1:].reset_index(drop=True)
    return out


@register("xau_im8w")
class XauIm8w(StrategyPlugin):
    id, name, symbol, order_prefix = "xau_im8w", "XAU IM8W (IM8 / WKS)", "XAUUSDT", "XAU8"
    timeframe = "5m"
    description = ("IM8: weekdays at 08:00 NY, trade the direction of the close vs the first 18:00+ NY candle open of "
                   "the previous evening. WKS: Sunday 18:05 NY, short if below Friday's 17:00 close. 8h timed exit, "
                   "maker-first execution at 2x.")
    research_status = "WRITTEN_RULES"
    # Note: the im8w_exact_1000 research module is absent, so research parity is not claimed (rules are verbatim).
    research = {"note": "Frozen written rules; no research OOS record supplied.", "initial_capital": 1000}
    history_minutes = 10 * 1440
    initial_capital = 1000.0

    def wants_bar(self, bar_open_ms: int) -> bool:
        return (bar_open_ms + MIN) % M5 == 0

    def evaluate(self, bars: Bars) -> dict | None:
        df = to_5m(bars)
        if df.empty or int(df.open_time.iloc[-1]) + M5 != int(bars.close_ms[-1]):
            return None
        sig = compute_signals(df)
        last = sig.iloc[-1]
        ref = float(last.reference) if np.isfinite(last.reference) else None
        unit = float(last.U) if np.isfinite(last.U) else None
        return {"signal_close_ms": int(last.close_time), "side": int(last.side), "tag": str(last.tag),
                "reference": ref, "U": unit, "close": float(last.close)}

    def make_policy(self, ctx: PolicyContext, wallet: Wallet) -> MakerFirstPolicy:
        return MakerFirstPolicy(ctx, wallet, MakerFirstConfig(leverage=float(self.cfg.get("leverage", 2.0))))

    def info(self) -> dict:
        d = super().info()
        d.update(sleeves=[{"id": 0, "name": "IM8"}, {"id": 1, "name": "WKS"}], leverage=self.cfg.get("leverage", 2.0))
        return d
