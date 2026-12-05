"""TakerSleeves: paper execution for the lab sleeve portfolios (aapl_lux_eq_omni, aapl_lux_eq_mr, googl_lux_eq_v3).

Mirrors lab/engine (fast + exact) and lab/runner/pipeline combination sizing:
- every selected sleeve is an independent strategy with ONE position slot; a signal while the slot is busy is skipped;
- an entry decided on a closed 1m bar is a market order sent at bar close + latency; paper fill = live ask (long) /
  bid (short) plus slip_market, taker fee;
- notional = sleeve_share x equity (sleeve_share = fraction / len(selected)), capped so total exposure stays within
  max_leverage x equity; quantity floored to the lot step; below min qty / notional -> skipped (never bumped up);
- stop and target are set from the entry fill and rounded to the tick; they are watched on every aggTrade print:
  stop -> fill at the print with slip_stop; taker target (touch triggers) -> fill at the print with half spread +
  slip_market; taker fee on both;
- time exit at the open of entry_bar + max_hold (= signal bar close + max_hold minutes) + latency;
- exit_long / exit_short flags on a closed bar close the position at that close + latency (market);
- cooldown_bars_after_stop: after a STOP exit, same-direction signals on bars opening before exit_bar + N are dropped;
- ruin: once equity <= ruin_fraction x initial capital no new entries open;
- funding is booked at each settlement while open: -side x qty x mark x rate.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

from backend.app.core.execution.policies.base import ExecutionPolicy, PolicyContext, nan_to_none
from backend.app.core.execution.wallet import Wallet

MIN_MS = 60_000


@dataclass
class SleeveSlot:
    sleeve: str
    sleeve_idx: int
    side: int
    qty: float
    entry_px: float
    entry_ms: int
    signal_close_ms: int
    stop: float | None
    target: float | None
    expires_ms: int
    fee_in: float
    target_taker: bool = True
    funding: float = 0.0
    exit_reason: str | None = None      # set when an exit is scheduled
    exit_due_ms: int | None = None

    @property
    def trade_id(self) -> str:
        return f"{self.sleeve_idx:02d}-{self.signal_close_ms}"


@dataclass
class PendingEntry:
    sleeve: str
    sleeve_idx: int
    side: int
    signal_close_ms: int
    due_ms: int
    stop_dist: float | None
    target_dist: float | None
    max_hold: int
    target_taker: bool


@dataclass
class SleeveConfig:
    setups: list[str]                     # full research setup list (index = research variant id)
    selected: list[int]                   # live sleeve selection (variant ids)
    fraction: float
    max_leverage: float
    ruin_fraction: float = 0.10
    cooldown_bars_after_stop: int = 0
    min_bars: int = 0                     # strategy warmup_bars


class TakerSleevesPolicy(ExecutionPolicy):
    name = "TakerSleeves"

    def __init__(self, ctx: PolicyContext, wallet: Wallet, cfg: SleeveConfig):
        super().__init__(ctx, wallet)
        self.cfg = cfg
        self.slots: dict[str, SleeveSlot] = {}
        self.pending: dict[str, PendingEntry] = {}
        self.cooldown: dict[str, dict[str, int]] = {}      # sleeve -> {"long": bar_open_ms_limit, "short": ...}
        self.last_decision_ms: int | None = None
        self.signals_seen = 0

    # --- sizing ------------------------------------------------------------------------------------------------
    @property
    def sleeve_share(self) -> float:
        return self.cfg.fraction / max(len(self.cfg.selected), 1)

    def _size(self, px: float) -> tuple[float, str]:
        eq = self.equity()
        if eq <= self.cfg.ruin_fraction * self.wallet.initial:
            return 0.0, "ruin: equity at or below ruin threshold"
        want = self.sleeve_share * eq
        room = self.cfg.max_leverage * eq - self.exposure()
        notional = min(want, max(room, 0.0))
        qty = self.ctx.contract.floor_qty(notional / px)
        ok, why = self.ctx.contract.valid_qty(qty, px)
        return (qty, "") if ok else (0.0, why)

    # --- decisions ---------------------------------------------------------------------------------------------
    def on_decision(self, decision: dict) -> None:
        """decision = {bar_open_ms, bar_close_ms, close, available_ms, sleeves: {setup: Signals.at(i)}}"""
        close_ms = decision["bar_close_ms"]
        self.last_decision_ms = close_ms
        due = max(close_ms, decision.get("available_ms", close_ms)) + self.ctx.costs.latency_ms
        for setup, d in decision["sleeves"].items():
            idx = self.cfg.setups.index(setup)
            slot = self.slots.get(setup)
            # signal exits for open positions
            if slot and slot.exit_reason is None:
                if (slot.side > 0 and d["exit_long"]) or (slot.side < 0 and d["exit_short"]):
                    slot.exit_reason, slot.exit_due_ms = "SIGNAL", due
                    self.dirty = True
            side = d["side"]
            if side == 0:
                continue
            self.signals_seen += 1
            did = f"{close_ms}-{idx:02d}"
            kind = "ENTER_LONG" if side > 0 else "ENTER_SHORT"
            if slot or setup in self.pending:
                self.record_decision(did, kind, "SKIPPED", close_ms, sleeve=setup, price=decision["close"],
                                     detail="sleeve busy (one position per sleeve)")
                continue
            cd = self.cooldown.get(setup, {}).get("long" if side > 0 else "short")
            if cd is not None and decision["bar_open_ms"] < cd:
                self.record_decision(did, kind, "SKIPPED", close_ms, sleeve=setup, price=decision["close"],
                                     detail="cooldown after stop-out")
                continue
            self.pending[setup] = PendingEntry(setup, idx, side, close_ms, due, nan_to_none(d["stop_dist"]),
                                               nan_to_none(d["target_dist"]), d["max_hold"], d["target_taker"])
            self.dirty = True
        self.on_timer(self.ctx.now_ms())

    # --- timers ------------------------------------------------------------------------------------------------
    def on_timer(self, now_ms: int) -> None:
        for setup, p in list(self.pending.items()):
            if now_ms >= p.due_ms:
                del self.pending[setup]
                self._enter(p, now_ms)
        for slot in list(self.slots.values()):
            if slot.exit_reason is None and now_ms >= slot.expires_ms:
                slot.exit_reason, slot.exit_due_ms = "TIME", slot.expires_ms
            if slot.exit_reason and slot.exit_due_ms is not None and now_ms >= slot.exit_due_ms:
                px = self.taker_price(-slot.side, self.ctx.costs.slip_market)
                if px:
                    self._exit(slot, px, now_ms, slot.exit_reason)

    # --- fills -------------------------------------------------------------------------------------------------
    def _cid(self, signal_close_ms: int, idx: int, leg: str) -> str:
        return f"{self.ctx.order_prefix}-{signal_close_ms}-{idx:02d}-{leg}"

    def _enter(self, p: PendingEntry, now_ms: int) -> None:
        did = f"{p.signal_close_ms}-{p.sleeve_idx:02d}"
        kind = "ENTER_LONG" if p.side > 0 else "ENTER_SHORT"
        cid = self._cid(p.signal_close_ms, p.sleeve_idx, "E")
        order_side = "BUY" if p.side > 0 else "SELL"
        px = self.taker_price(p.side, self.ctx.costs.slip_market)
        if px is None:
            self.record_decision(did, kind, "SKIPPED", p.signal_close_ms, sleeve=p.sleeve, detail="no market price")
            self.ctx.log("WARNING", f"{p.sleeve}: entry skipped, no quote or trade price")
            return
        qty, why = self._size(px)
        if qty <= 0:
            self.record_decision(did, kind, "SKIPPED", p.signal_close_ms, sleeve=p.sleeve, price=px, detail=why)
            self.record_order(client_order_id=cid, sleeve=p.sleeve, intent="ENTRY", side=order_side,
                              order_type="MARKET", target_price=px, status="SKIPPED", reason=why)
            return
        fee = qty * px * self.ctx.costs.taker_fee
        self.wallet.pay_fee(fee)
        tick = self.ctx.contract
        stop = tick.round_price(px - p.side * p.stop_dist) if p.stop_dist else None
        target = tick.round_price(px + p.side * p.target_dist) if p.target_dist else None
        slot = SleeveSlot(p.sleeve, p.sleeve_idx, p.side, qty, px, now_ms, p.signal_close_ms, stop, target,
                          p.signal_close_ms + p.max_hold * MIN_MS + self.ctx.costs.latency_ms, fee, p.target_taker)
        self.slots[p.sleeve] = slot
        self.record_order(client_order_id=cid, sleeve=p.sleeve, intent="ENTRY", side=order_side, order_type="MARKET",
                          qty=qty, target_price=px, fill_price=px, fee=fee, liquidity="TAKER", status="FILLED",
                          reason=f"{p.sleeve} entry")
        detail = f"stop {stop if stop else '-'} / target {target if target else 'time exit'} / hold {p.max_hold}m"
        self.record_decision(did, kind, "EXECUTED", now_ms, sleeve=p.sleeve, price=px, qty=qty, detail=detail)
        self.dirty = True

    def on_trade(self, px: float, qty: float, buyer_is_maker: bool, ts_ms: int) -> None:
        c = self.ctx.costs
        for slot in list(self.slots.values()):
            if slot.exit_reason is not None or ts_ms <= slot.entry_ms:
                continue
            s = slot.side
            if slot.stop is not None and (px <= slot.stop if s > 0 else px >= slot.stop):
                self._exit(slot, px * (1 - s * c.slip_stop), ts_ms, "STOP")
            elif slot.target is not None and (px >= slot.target if s > 0 else px <= slot.target):
                self._exit(slot, px * (1 - s * (c.half_spread + c.slip_market)), ts_ms, "TARGET")

    def _exit(self, slot: SleeveSlot, px: float, now_ms: int, reason: str) -> None:
        fee_out = slot.qty * px * self.ctx.costs.taker_fee
        self.wallet.pay_fee(fee_out)
        self.wallet.book_pnl(slot.side * slot.qty * (px - slot.entry_px))
        self.slots.pop(slot.sleeve, None)
        cid = self._cid(slot.signal_close_ms, slot.sleeve_idx, "X")
        self.record_order(client_order_id=cid, sleeve=slot.sleeve, intent="EXIT",
                          side="SELL" if slot.side > 0 else "BUY", order_type="MARKET", qty=slot.qty,
                          target_price=slot.stop if reason == "STOP" else (slot.target if reason == "TARGET" else px),
                          fill_price=px, fee=fee_out, liquidity="TAKER", status="FILLED", reason=reason)
        t = self.record_trade(trade_id=f"{self.ctx.order_prefix}-{slot.trade_id}", sleeve=slot.sleeve, side=slot.side,
                              qty=slot.qty, entry_ms=slot.entry_ms, exit_ms=now_ms, entry_px=slot.entry_px,
                              exit_px=px, fees=slot.fee_in + fee_out, funding=slot.funding, exit_reason=reason)
        self.record_decision(f"{slot.signal_close_ms}-{slot.sleeve_idx:02d}-X", "EXIT", "EXECUTED", now_ms,
                             sleeve=slot.sleeve, price=px, qty=slot.qty,
                             detail=f"{reason} | net {t['net']:+.2f} USDT ({t['net_bp']:+.1f} bp)")
        if reason == "STOP" and self.cfg.cooldown_bars_after_stop > 0:
            exit_bar = now_ms // MIN_MS * MIN_MS
            self.cooldown.setdefault(slot.sleeve, {})["long" if slot.side > 0 else "short"] = (
                exit_bar + self.cfg.cooldown_bars_after_stop * MIN_MS)
        self.dirty = True

    def on_funding(self, rate: float, mark: float, settle_ms: int) -> None:
        for slot in self.slots.values():
            if slot.entry_ms < settle_ms:
                amt = -slot.side * slot.qty * mark * rate
                slot.funding += amt
                self.wallet.book_funding(amt)
                self.dirty = True

    # --- views -------------------------------------------------------------------------------------------------
    def positions(self) -> list[dict]:
        return [{"sleeve": s.sleeve, "side": s.side, "qty": s.qty, "entry_px": s.entry_px, "entry_ms": s.entry_ms,
                 "stop": s.stop, "target": s.target, "expires_ms": s.expires_ms, "funding": s.funding,
                 "exiting": s.exit_reason} for s in self.slots.values()]

    def working_orders(self) -> list[dict]:
        return [{"sleeve": p.sleeve, "side": p.side, "due_ms": p.due_ms, "type": "MARKET"} for p in self.pending.values()]

    def describe(self) -> dict:
        names = [self.cfg.setups[i] for i in self.cfg.selected]
        return {"policy": self.name, "sleeves": names, "sleeve_share": self.sleeve_share,
                "fraction": self.cfg.fraction, "max_leverage": self.cfg.max_leverage,
                "cooldown_bars_after_stop": self.cfg.cooldown_bars_after_stop,
                "open_sleeves": len(self.slots), "last_decision_ms": self.last_decision_ms,
                "signals_seen": self.signals_seen}

    def to_state(self) -> dict:
        return {"wallet": self.wallet.to_dict(), "slots": [asdict(s) for s in self.slots.values()],
                "cooldown": self.cooldown, "signals_seen": self.signals_seen}

    def load_state(self, state: dict) -> None:
        self.wallet.__dict__.update(state["wallet"])
        self.slots = {}
        for s in state.get("slots", []):
            if s["sleeve"] in self.cfg.setups:
                self.slots[s["sleeve"]] = SleeveSlot(**s)
        self.cooldown = state.get("cooldown", {})
        self.signals_seen = state.get("signals_seen", 0)
