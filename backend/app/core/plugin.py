"""Strategy plug-in contract and registry.

A plug-in supplies (1) its identity and research metadata, (2) what market data it needs, (3) a pure `evaluate(bars)`
that turns closed 1m bars into a decision (run off the event loop), and (4) the execution policy that acts on those
decisions. Everything else (market data, ledger, wallets, metrics, API, dashboard) is shared core.

To add a strategy: create a module under backend/app/strategies/, subclass StrategyPlugin, decorate it with
@register("your_kind"), and add an entry with `kind: your_kind` to config/app.yaml.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable

from backend.app.core.bars import Bars
from backend.app.core.execution.policies.base import ExecutionPolicy, PolicyContext
from backend.app.core.execution.wallet import Wallet

REGISTRY: dict[str, type["StrategyPlugin"]] = {}


def register(kind: str) -> Callable:
    def deco(cls):
        REGISTRY[kind] = cls
        cls.kind = kind
        return cls
    return deco


class StrategyPlugin(ABC):
    kind = "base"
    # identity (set by subclass or config)
    id: str = ""
    name: str = ""
    symbol: str = ""
    order_prefix: str = ""
    timeframe: str = "1m"
    description: str = ""
    research_status: str = ""           # REJECTED | RESEARCH_ONLY | WRITTEN_RULES ...
    research: dict = {}                 # OOS metrics from the research report (shown on Statistics)
    warnings: list[str] = []
    # data needs
    history_minutes: int = 30 * 1440
    min_bars: int = 0
    needs_premium: bool = False
    needs_oi: bool = False
    initial_capital: float = 1_000.0

    def __init__(self, cfg: dict):
        self.cfg = cfg
        for k in ("id", "name", "symbol", "order_prefix", "initial_capital", "history_minutes"):
            if k in cfg:
                setattr(self, k, cfg[k])
        self.warnings = list(self.warnings)

    def wants_bar(self, bar_open_ms: int) -> bool:
        """Whether a closed 1m bar triggers an evaluation (e.g. only 5m closes)."""
        return True

    @abstractmethod
    def evaluate(self, bars: Bars) -> dict | None:
        """Pure decision on the last closed bar. Runs in a worker thread; must not touch policy state."""

    @abstractmethod
    def make_policy(self, ctx: PolicyContext, wallet: Wallet) -> ExecutionPolicy: ...

    def info(self) -> dict:
        return {"id": self.id, "name": self.name, "symbol": self.symbol, "kind": self.kind,
                "timeframe": self.timeframe, "description": self.description,
                "research_status": self.research_status, "research": self.research, "warnings": self.warnings,
                "initial_capital": self.initial_capital}
