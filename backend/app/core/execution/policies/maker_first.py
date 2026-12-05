"""MakerFirst: paper execution for XAU IM8W, exactly as written in its paper-execution spec.

- one position or working entry; signals are skipped while that slot is occupied;
- entry submission no earlier than signal close + 150 ms and decision-available + 150 ms; a decision available a minute
  or more after the signal close is skipped;
- maker attempt: buy at the public bid / sell at the public ask at submission, limit fixed for 5 minutes; a later
  aggTrade must print at least one tick THROUGH the limit to fill it fully at the limit (a touch does not fill);
- market fallback: at/after the deadline the next eligible print fills at the fresh ask (buy) / bid (sell) + 1 bp
  adverse; with no fresh quote the touch is inferred from the print's aggressor side; an order that never got a quote
  for its maker attempt falls back at the nominal five-minute deadline;
- quantity at the entry fill: floor((lev x wallet) / (fill x (1 + 2 x entry_fee_rate)) / step) x step, fixed to exit;
- timed exit eligible at signal close + 8 h + 150 ms (entry fill time does not move it), same maker->market path;
- fees 2 bp maker / 5 bp taker per fill; funding side x qty x mark x rate deducted per settlement in (entry, exit].
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from backend.app.core.execution.policies.base import ExecutionPolicy, PolicyContext
from backend.app.core.execution.wallet import Wallet

MIN_MS = 60_000
HOUR_MS = 3_600_000


@dataclass
class MakerFirstConfig:
    leverage: float = 2.0
    hold_ms: int = 8 * HOUR_MS
    maker_wait_ms: int = 5 * MIN_MS
    max_decision_delay_ms: int = MIN_MS
    fallback_slip: float = 0.0001


@dataclass
class WorkingOrder:
    intent: str                 # ENTRY | EXIT
    side: int                   # +1 buy, -1 sell
    submit_ms: int
    deadline_ms: int
    limit_px: float | None = None
    submitted: bool = False


@dataclass
class Slot:
    signal_close_ms: int
    side: int                   # position direction
    tag: str
    reference: float | None
    phase: str                  # ENTRY_WORKING | OPEN | EXIT_WORKING
    order: WorkingOrder | None = None
    qty: float = 0.0
    entry_px: float = 0.0
    entry_ms: int = 0
    entry_fee: float = 0.0
    entry_liq: str = ""
    funding: float = 0.0
    exit_eligible_ms: int = 0
    stop: float | None = None   # manual overrides (dashboard), none by default
    target: float | None = None


class MakerFirstPolicy(ExecutionPolicy):
    name = "MakerFirst"

    def __init__(self, ctx: PolicyContext, wallet: Wallet, cfg: MakerFirstConfig | None = None):
        super().__init__(ctx, wallet)
        self.cfg = cfg or MakerFirstConfig()
        self.slot: Slot | None = None
        self.last_decision_ms: int | None = None
        self.last_signal: dict | None = None

    # --- decisions ---------------------------------------------------------------------------------------------
    def on_decision(self, decision: dict) -> None:
        """decision = {signal_close_ms, side, tag, reference, U, available_ms, close}"""
        close_ms = decision["signal_close_ms"]
        self.last_decision_ms = close_ms
        side, tag = decision["side"], decision["tag"]
        if not tag:
            return
        self.last_signal = decision
        did = f"{close_ms}"
        if side == 0:
            self.record_decision(did, f"{tag} NO SIGNAL", "SKIPPED", close_ms, sleeve=tag, price=decision["close"],
                                 detail=f"close {decision['close']} vs reference {decision.get('reference')}")
            return
        kind = "ENTER_LONG" if side > 0 else "ENTER_SHORT"
        if self.slot is not None:
            self.record_decision(did, kind, "SKIPPED", close_ms, sleeve=tag, price=decision["close"],
                                 detail="slot occupied (one position or working entry)")
            return
        available = decision.get("available_ms", close_ms)
        if available - close_ms >= self.cfg.max_decision_delay_ms:
            self.record_decision(did, kind, "SKIPPED", close_ms, sleeve=tag, price=decision["close"],
                                 detail=f"decision available {available - close_ms} ms after signal close")
            self.ctx.log("WARNING", f"IM8W {tag} skipped: decision late by {available - close_ms} ms")
            return
        lat = self.ctx.costs.latency_ms
        submit = max(close_ms + lat, available + lat)
        self.slot = Slot(close_ms, side, tag, decision.get("reference"), "ENTRY_WORKING",
                         WorkingOrder("ENTRY", side, submit, submit + self.cfg.maker_wait_ms),
                         exit_eligible_ms=close_ms + self.cfg.hold_ms + lat)
        self.record_decision(did, kind, "WORKING", close_ms, sleeve=tag, price=decision["close"],
                             detail=f"{tag}: close {decision['close']} vs reference {decision.get('reference')}")
        self.dirty = True
        self.on_timer(self.ctx.now_ms())

    # --- order lifecycle ---------------------------------------------------------------------------------------
    def _cid(self, leg: str) -> str:
        return f"{self.ctx.order_prefix}-{self.slot.signal_close_ms}-{leg}"

    def _submit(self, now_ms: int) -> None:
        o = self.slot.order
        q = self.fresh_quote()
        if q is None:
            return              # wait for a quote; the deadline still applies
        o.limit_px = q[0] if o.side > 0 else q[1]
        o.submitted = True
        leg = "E" if o.intent == "ENTRY" else "X"
        self.record_order(client_order_id=self._cid(leg), sleeve=self.slot.tag, intent=o.intent,
                          side="BUY" if o.side > 0 else "SELL", order_type="LIMIT", target_price=o.limit_px,
                          qty=self.slot.qty if o.intent == "EXIT" else None, status="WORKING",
                          reason="maker attempt (5 min)", created_ms=now_ms)
        self.dirty = True

    def on_timer(self, now_ms: int) -> None:
        s = self.slot
        if s is None:
            return
        if s.phase == "OPEN" and now_ms >= s.exit_eligible_ms:
            s.phase = "EXIT_WORKING"
            s.order = WorkingOrder("EXIT", -s.side, now_ms, now_ms + self.cfg.maker_wait_ms)
            self.dirty = True
        o = s.order
        if o is None:
            return
        if not o.submitted and now_ms >= o.submit_ms and now_ms < o.deadline_ms:
            self._submit(now_ms)
        if not o.submitted and now_ms >= o.deadline_ms:
            # never got a quote for the maker attempt: fall back at the nominal deadline
            px = self.taker_price(o.side, self.cfg.fallback_slip)
            if px:
                self._fill(px, now_ms, "TAKER", "market fallback (no quote during maker window)")

    def on_trade(self, px: float, qty: float, buyer_is_maker: bool, ts_ms: int) -> None:
        s = self.slot
        if s is None:
            return
        if s.phase == "OPEN":
            self._check_manual_levels(px, ts_ms)
            return
        o = s.order
        if o is None or not o.submitted or ts_ms <= o.submit_ms:
            return
        tick = self.ctx.contract.tick
        if ts_ms < o.deadline_ms:
            through = px <= o.limit_px - tick + 1e-9 if o.side > 0 else px >= o.limit_px + tick - 1e-9
            if through:
                self._fill(o.limit_px, ts_ms, "MAKER", "maker fill (traded through)")
            return
        # market fallback on the next eligible print at/after the deadline
        q = self.fresh_quote()
        if q:
            ref = q[1] if o.side > 0 else q[0]
        else:   # infer the touch from the aggressor: buyer_is_maker -> a sell hit the bid
            if o.side > 0:
                ref = px if not buyer_is_maker else px + tick
            else:
                ref = px if buyer_is_maker else px - tick
        self._fill(ref * (1 + o.side * self.cfg.fallback_slip), ts_ms, "TAKER", "market fallback after maker window")

    def _check_manual_levels(self, px: float, ts_ms: int) -> None:
        s = self.slot
        hit = None
        if s.stop is not None and (px <= s.stop if s.side > 0 else px >= s.stop):
            hit = "MANUAL_STOP"
        elif s.target is not None and (px >= s.target if s.side > 0 else px <= s.target):
            hit = "MANUAL_TP"
        if hit:
            s.phase = "EXIT_WORKING"
            s.order = WorkingOrder("EXIT", -s.side, ts_ms, ts_ms, submitted=True, limit_px=px)
            fill = self.taker_price(-s.side, self.cfg.fallback_slip) or px
            self._fill(fill, ts_ms, "TAKER", hit)

    def _fill(self, px: float, ts_ms: int, liquidity: str, reason: str) -> None:
        s, o = self.slot, self.slot.order
        fee_rate = self.ctx.costs.maker_fee if liquidity == "MAKER" else self.ctx.costs.taker_fee
        if o.intent == "ENTRY":
            step = self.ctx.contract.step
            qty = math.floor((self.cfg.leverage * self.wallet.cash) / (px * (1 + 2 * fee_rate)) / step + 1e-9) * step
            qty = round(qty, 10)
            ok, why = self.ctx.contract.valid_qty(qty, px)
            if not ok:
                self.record_order(client_order_id=self._cid("E"), sleeve=s.tag, intent="ENTRY",
                                  side="BUY" if o.side > 0 else "SELL", order_type=o.limit_px and "LIMIT" or "MARKET",
                                  target_price=o.limit_px, status="CANCELED", reason=why)
                self.record_decision(f"{s.signal_close_ms}", "ENTER_LONG" if s.side > 0 else "ENTER_SHORT",
                                     "SKIPPED", ts_ms, sleeve=s.tag, price=px, detail=why)
                self.slot = None
                self.dirty = True
                return
            fee = qty * px * fee_rate
            self.wallet.pay_fee(fee)
            s.qty, s.entry_px, s.entry_ms, s.entry_fee, s.entry_liq = qty, px, ts_ms, fee, liquidity
            s.phase, s.order = "OPEN", None
            self.record_order(client_order_id=self._cid("E"), sleeve=s.tag, intent="ENTRY",
                              side="BUY" if o.side > 0 else "SELL",
                              order_type="LIMIT" if liquidity == "MAKER" else "MARKET", qty=qty,
                              target_price=o.limit_px, fill_price=px, fee=fee, liquidity=liquidity, status="FILLED",
                              reason=reason, created_ms=o.submit_ms, updated_ms=ts_ms)
            self.record_decision(f"{s.signal_close_ms}", "ENTER_LONG" if s.side > 0 else "ENTER_SHORT", "EXECUTED",
                                 ts_ms, sleeve=s.tag, price=px, qty=qty, detail=f"{reason}; exit due 8h after signal")
        else:
            fee = s.qty * px * fee_rate
            self.wallet.pay_fee(fee)
            self.wallet.book_pnl(s.side * s.qty * (px - s.entry_px))
            self.record_order(client_order_id=self._cid("X"), sleeve=s.tag, intent="EXIT",
                              side="BUY" if o.side > 0 else "SELL",
                              order_type="LIMIT" if liquidity == "MAKER" else "MARKET", qty=s.qty,
                              target_price=o.limit_px, fill_price=px, fee=fee, liquidity=liquidity, status="FILLED",
                              reason=reason, created_ms=o.submit_ms, updated_ms=ts_ms)
            t = self.record_trade(trade_id=f"{self.ctx.order_prefix}-{s.signal_close_ms}", sleeve=s.tag, side=s.side,
                                  qty=s.qty, entry_ms=s.entry_ms, exit_ms=ts_ms, entry_px=s.entry_px, exit_px=px,
                                  fees=s.entry_fee + fee, funding=s.funding,
                                  exit_reason="TIME" if not reason.startswith("MANUAL") else reason)
            self.record_decision(f"{s.signal_close_ms}-X", "EXIT", "EXECUTED", ts_ms, sleeve=s.tag, price=px,
                                 qty=s.qty, detail=f"{reason} | net {t['net']:+.2f} USDT")
            self.slot = None
        self.dirty = True

    def on_funding(self, rate: float, mark: float, settle_ms: int) -> None:
        s = self.slot
        if s and s.phase in ("OPEN", "EXIT_WORKING") and s.entry_ms < settle_ms:
            amt = -s.side * s.qty * mark * rate
            s.funding += amt
            self.wallet.book_funding(amt)
            self.dirty = True

    # --- manual overrides --------------------------------------------------------------------------------------
    def set_levels(self, stop: float | None, target: float | None) -> bool:
        if self.slot is None or self.slot.phase != "OPEN":
            return False
        self.slot.stop, self.slot.target = stop, target
        self.dirty = True
        return True

    # --- views -------------------------------------------------------------------------------------------------
    def positions(self) -> list[dict]:
        s = self.slot
        if s is None or s.phase == "ENTRY_WORKING":
            return []
        return [{"sleeve": s.tag, "side": s.side, "qty": s.qty, "entry_px": s.entry_px, "entry_ms": s.entry_ms,
                 "stop": s.stop, "target": s.target, "expires_ms": s.exit_eligible_ms, "funding": s.funding,
                 "exiting": "TIME" if s.phase == "EXIT_WORKING" else None}]

    def working_orders(self) -> list[dict]:
        s = self.slot
        if s is None or s.order is None:
            return []
        o = s.order
        return [{"sleeve": s.tag, "side": o.side, "intent": o.intent, "limit_px": o.limit_px, "due_ms": o.deadline_ms,
                 "type": "LIMIT"}]

    def describe(self) -> dict:
        s = self.slot
        return {"policy": self.name, "leverage": self.cfg.leverage, "hold_hours": self.cfg.hold_ms / HOUR_MS,
                "phase": s.phase if s else "FLAT", "last_decision_ms": self.last_decision_ms,
                "last_signal": self.last_signal, "sleeves": ["IM8", "WKS"]}

    def to_state(self) -> dict:
        s = None
        if self.slot:
            s = asdict(self.slot)
        return {"wallet": self.wallet.to_dict(), "slot": s, "last_signal": self.last_signal}

    def load_state(self, state: dict) -> None:
        self.wallet.__dict__.update(state["wallet"])
        s = state.get("slot")
        if s:
            o = s.pop("order", None)
            self.slot = Slot(**s, order=WorkingOrder(**o) if o else None)
        self.last_signal = state.get("last_signal")
