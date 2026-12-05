"""Exchange contract rules (tick, lot step, quantity limits, min notional) and rounding helpers."""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Contract:
    symbol: str
    tick: float
    step: float
    min_qty: float
    max_qty: float          # MARKET_LOT_SIZE max (the tighter of the two for taker orders)
    min_notional: float

    def round_price(self, px: float) -> float:
        return round(round(px / self.tick) * self.tick, 10)

    def floor_qty(self, qty: float) -> float:
        # small epsilon guards against 0.9999999 * step floating error
        return round(math.floor(qty / self.step + 1e-9) * self.step, 10)

    def valid_qty(self, qty: float, px: float) -> tuple[bool, str]:
        if qty < self.min_qty:
            return False, f"qty {qty} < min_qty {self.min_qty}"
        if qty > self.max_qty:
            return False, f"qty {qty} > max_qty {self.max_qty}"
        if qty * px < self.min_notional:
            return False, f"notional {qty * px:.2f} < min_notional {self.min_notional}"
        return True, ""

    @classmethod
    def from_exchange_info(cls, s: dict) -> "Contract":
        f = {x["filterType"]: x for x in s["filters"]}
        lot, mlot = f["LOT_SIZE"], f.get("MARKET_LOT_SIZE", f["LOT_SIZE"])
        return cls(
            symbol=s["symbol"],
            tick=float(f["PRICE_FILTER"]["tickSize"]),
            step=float(lot["stepSize"]),
            min_qty=float(lot["minQty"]),
            max_qty=min(float(lot["maxQty"]), float(mlot["maxQty"])),
            min_notional=float(f.get("MIN_NOTIONAL", {}).get("notional", 5.0)),
        )
