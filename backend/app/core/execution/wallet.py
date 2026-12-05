"""Per-strategy virtual USDT wallet: cash ledger with fees, funding and realized P&L."""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass
class Wallet:
    initial: float
    cash: float
    fees: float = 0.0           # total fees paid (positive number)
    funding: float = 0.0        # total funding received (negative = paid)
    realized_gross: float = 0.0  # price P&L of closed legs, before fees/funding
    peak_equity: float = 0.0
    max_drawdown: float = 0.0   # fraction, positive

    @classmethod
    def new(cls, initial: float) -> "Wallet":
        return cls(initial=initial, cash=initial, peak_equity=initial)

    def pay_fee(self, fee: float):
        self.cash -= fee
        self.fees += fee

    def book_pnl(self, gross: float):
        self.cash += gross
        self.realized_gross += gross

    def book_funding(self, amount: float):
        self.cash += amount
        self.funding += amount

    def mark(self, equity: float):
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.peak_equity > 0:
            self.max_drawdown = max(self.max_drawdown, 1.0 - equity / self.peak_equity)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Wallet":
        return cls(**d)
