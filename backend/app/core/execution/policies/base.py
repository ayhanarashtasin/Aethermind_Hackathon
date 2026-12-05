"""Execution policy contract. A policy owns one strategy's positions and orders and turns the strategy's decisions plus
live market events into simulated (PAPER) fills, ledger rows and wallet changes. Every policy runs on the engine's
event loop thread only; plugins compute decisions off-thread and hand them over."""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable

from backend.app.core.execution.contract import Contract
from backend.app.core.execution.wallet import Wallet
from backend.app.core.store import Store


@dataclass
class Costs:
    taker_fee: float = 0.0005
    maker_fee: float = 0.0002
    half_spread: float = 0.00005     # used only when no live quote is available
    slip_market: float = 0.00005
    slip_stop: float = 0.0002
    latency_ms: int = 150


@dataclass
class PolicyContext:
    strategy_id: str
    order_prefix: str
    symbol: str
    contract: Contract
    store: Store
    market: object                   # MarketHub (bid, ask, quote_ms, last_px, mark)
    now_ms: Callable[[], int]
    costs: Costs = field(default_factory=Costs)
    quote_stale_ms: int = 5_000

    def log(self, level: str, message: str):
        self.store.incident(self.now_ms(), level, self.strategy_id, message)


class ExecutionPolicy(ABC):
    name = "policy"

    def __init__(self, ctx: PolicyContext, wallet: Wallet):
        self.ctx = ctx
        self.wallet = wallet
        self.dirty = False

    # --- events (override what you need) -----------------------------------------------------------------------
    @abstractmethod
    def on_decision(self, decision: dict) -> None: ...

    def on_trade(self, px: float, qty: float, buyer_is_maker: bool, ts_ms: int) -> None: ...

    def on_timer(self, now_ms: int) -> None: ...

    def on_funding(self, rate: float, mark: float, settle_ms: int) -> None: ...

    # --- views -------------------------------------------------------------------------------------------------
    @abstractmethod
    def positions(self) -> list[dict]: ...

    def working_orders(self) -> list[dict]:
        return []

    def describe(self) -> dict:
        return {}

    @abstractmethod
    def to_state(self) -> dict: ...

    @abstractmethod
    def load_state(self, state: dict) -> None: ...

    # --- shared helpers ----------------------------------------------------------------------------------------
    def mark_price(self) -> float | None:
        m = self.ctx.market
        return m.last_px or m.mark

    def unrealized(self, px: float | None = None) -> float:
        px = px if px is not None else self.mark_price()
        if not px:
            return 0.0
        return sum(p["side"] * p["qty"] * (px - p["entry_px"]) for p in self.positions())

    def equity(self, px: float | None = None) -> float:
        return self.wallet.cash + self.unrealized(px)

    def exposure(self, px: float | None = None) -> float:
        px = px if px is not None else self.mark_price()
        return sum(p["qty"] * (px or p["entry_px"]) for p in self.positions())

    def fresh_quote(self) -> tuple[float, float] | None:
        m = self.ctx.market
        if m.bid and m.ask and m.quote_recv_ms and self.ctx.now_ms() - m.quote_recv_ms <= self.ctx.quote_stale_ms:
            return m.bid, m.ask
        return None

    def taker_price(self, side: int, slip: float) -> float | None:
        """Paper market fill: live ask (buy) / bid (sell) plus adverse slippage; falls back to last trade +- half spread."""
        q = self.fresh_quote()
        if q:
            ref = q[1] if side > 0 else q[0]
        else:
            last = self.ctx.market.last_px
            if not last:
                return None
            ref = last * (1 + side * self.ctx.costs.half_spread)
        return ref * (1 + side * slip)

    def record_order(self, **o) -> None:
        now = self.ctx.now_ms()
        o.setdefault("created_ms", now)
        o.setdefault("updated_ms", now)
        o["strategy_id"] = self.ctx.strategy_id
        self.ctx.store.upsert_order(o)

    def record_decision(self, decision_id: str, kind: str, status: str, ts_ms: int, **kw) -> None:
        self.ctx.store.insert_decision({"decision_id": f"{self.ctx.strategy_id}:{decision_id}",
                                        "strategy_id": self.ctx.strategy_id, "ts_ms": ts_ms, "kind": kind,
                                        "status": status, **kw})

    def record_trade(self, *, trade_id: str, sleeve: str | None, side: int, qty: float, entry_ms: int, exit_ms: int,
                     entry_px: float, exit_px: float, fees: float, funding: float, exit_reason: str) -> dict:
        gross = side * qty * (exit_px - entry_px)
        net = gross - fees + funding
        notional = qty * entry_px
        t = {"trade_id": trade_id, "strategy_id": self.ctx.strategy_id, "sleeve": sleeve,
             "side": "LONG" if side > 0 else "SHORT", "qty": qty, "entry_ms": entry_ms, "exit_ms": exit_ms,
             "entry_px": entry_px, "exit_px": exit_px, "gross": gross, "fees": fees, "funding": funding, "net": net,
             "net_bp": (net / notional * 1e4) if notional > 0 else 0.0, "exit_reason": exit_reason}
        self.ctx.store.insert_trade(t)
        return t


def nan_to_none(x):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else x
