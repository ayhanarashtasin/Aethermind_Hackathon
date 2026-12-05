"""Engine: builds one MarketHub per symbol and one (plug-in, policy, wallet) runner per enabled strategy.

Rules that protect research integrity:
- decisions are only taken on bars that CLOSE after the engine started (history is used for indicators only, never
  for simulated trades), and never on bars recovered by REST repair;
- strategy evaluation runs in a worker thread on an immutable snapshot; every policy mutation happens on the loop.
"""
from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from backend.app.core.execution.contract import Contract
from backend.app.core.execution.policies.base import Costs, ExecutionPolicy, PolicyContext
from backend.app.core.execution.wallet import Wallet
from backend.app.core.market.binance_rest import BinanceRest
from backend.app.core.market.hub import MarketHub, StreamMux
from backend.app.core.plugin import REGISTRY, StrategyPlugin
from backend.app.core.store import Store
from backend.app.strategies.xau_im8w.trend_feed import SYMBOL as XAU_SYMBOL, XauTrendFeed

log = logging.getLogger("engine")
MIN_MS = 60_000


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class Runner:
    plugin: StrategyPlugin
    policy: ExecutionPolicy
    hub: MarketHub
    last_eval_ms: int | None = None
    last_eval_duration_ms: float | None = None
    evals: int = 0
    errors: int = 0
    last_error: str | None = None
    busy: bool = False
    pending_bar: int | None = None
    trend: XauTrendFeed | None = None


class Engine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.mode = cfg.get("mode", "PAPER").upper()
        if self.mode != "PAPER":
            raise ValueError("Only PAPER mode is implemented; live order routing is an interface (see PLAN.md).")
        self.store = Store(cfg.get("database", "data/ledger.sqlite3"))
        self.rest = BinanceRest()
        self.hubs: dict[str, MarketHub] = {}
        self.runners: dict[str, Runner] = {}
        self.contracts: dict[str, Contract] = {}
        self.started_ms = now_ms()
        self.pool = ThreadPoolExecutor(max_workers=int(cfg.get("workers", 4)), thread_name_prefix="eval")
        self._tasks: list[asyncio.Task] = []
        self.ready = False
        c = cfg.get("costs", {})
        self.costs = Costs(**{k: v for k, v in c.items() if k in Costs.__dataclass_fields__})

    def incident(self, level: str, source: str, message: str):
        log.log(logging.WARNING if level == "WARNING" else (logging.ERROR if level == "ERROR" else logging.INFO),
                "%s: %s", source, message)
        self.store.incident(now_ms(), level, source, message)

    # --- startup -----------------------------------------------------------------------------------------------
    def build(self):
        for sc in self.cfg.get("strategies", []):
            if not sc.get("enabled", True):
                continue
            kind = sc["kind"]
            if kind not in REGISTRY:
                raise ValueError(f"unknown strategy kind {kind!r}; registered: {sorted(REGISTRY)}")
            plugin = REGISTRY[kind](sc)
            hub = self.hubs.get(plugin.symbol)
            if hub is None:
                hub = self.hubs[plugin.symbol] = MarketHub(plugin.symbol, self.rest, self.incident)
            hub.history_minutes = max(hub.history_minutes, plugin.history_minutes)
            hub.needs_premium |= plugin.needs_premium
            hub.needs_oi |= plugin.needs_oi
            trend = None
            forecast = sc.get("trend_forecast", {})
            if plugin.kind == "xau_im8w" and plugin.symbol == XAU_SYMBOL and forecast.get("enabled", False):
                trend = XauTrendFeed(self.rest, forecast.get("training_data"))
            self.runners[plugin.id] = Runner(plugin, None, hub, trend=trend)  # policy after contracts are known

    async def start(self):
        self.build()
        info = await self.rest.exchange_info()
        by_sym = {s["symbol"]: s for s in info["symbols"]}
        for sym in self.hubs:
            if sym not in by_sym:
                raise ValueError(f"{sym} not listed on Binance USD-M")
            self.contracts[sym] = Contract.from_exchange_info(by_sym[sym])
        for r in self.runners.values():
            p = r.plugin
            ctx = PolicyContext(strategy_id=p.id, order_prefix=p.order_prefix or p.id.upper(), symbol=p.symbol,
                                contract=self.contracts[p.symbol], store=self.store, market=r.hub, now_ms=now_ms,
                                costs=self.costs)
            wallet = Wallet.new(float(p.initial_capital))
            r.policy = p.make_policy(ctx, wallet)
            self._reset_if_capital_changed(p)
            saved = self.store.load_state(p.id)
            if saved:
                try:
                    r.policy.load_state(saved)
                    self.incident("INFO", p.id, f"restored state: equity cash {r.policy.wallet.cash:.2f}, "
                                                f"{len(r.policy.positions())} open position(s)")
                except Exception as exc:  # noqa: BLE001
                    self.incident("ERROR", p.id, f"state restore failed, starting flat: {exc}")
        await asyncio.gather(*(h.warmup() for h in self.hubs.values()))
        for r in self.runners.values():
            hub = r.hub
            hub.on_bar.append(lambda t, r=r: self._on_bar(r, t))
            hub.on_trade.append(lambda px, q, m, ts, r=r: self._guard(r, r.policy.on_trade, px, q, m, ts))
            hub.on_funding.append(lambda rate, mark, ts, r=r: self._guard(r, r.policy.on_funding, rate, mark, ts))
        for h in self.hubs.values():
            h.start()
        self.mux = StreamMux(self.hubs, self.incident)
        self.mux.start()
        self.started_ms = now_ms()
        self._tasks.append(asyncio.create_task(self._timer_loop()))
        for r in self.runners.values():
            if r.trend is not None:
                self._tasks.append(asyncio.create_task(r.trend.run()))
        self.ready = True
        self.incident("INFO", "engine", f"started in {self.mode} mode with {len(self.runners)} strategies on "
                                        f"{', '.join(self.hubs)}")

    def _reset_if_capital_changed(self, p: StrategyPlugin):
        """If the configured starting capital differs from the ledger's and the strategy never traded and holds
        nothing, start it fresh at the new capital. A strategy with history keeps its ledger (and a warning)."""
        cap = float(p.initial_capital)
        saved = self.store.load_state(p.id)
        old = saved["wallet"]["initial"] if saved else self.store.first_equity(p.id)
        if old is None or abs(old - cap) < 1e-9:
            return
        has_pos = bool(saved and (saved.get("slots") or saved.get("slot")))
        if not self.store.trades(p.id, limit=1) and not has_pos:
            self.store.reset_strategy(p.id)
            self.incident("INFO", p.id, f"starting capital changed {old:,.2f} -> {cap:,.2f}; fresh ledger (no trades)")
        else:
            self.incident("WARNING", p.id, f"config capital {cap:,.2f} differs from ledger {old:,.2f}; keeping the "
                                           "ledger because the strategy has trades or open positions")

    async def stop(self):
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if getattr(self, 'mux', None):
            await self.mux.stop()
        for h in self.hubs.values():
            await h.stop()
        for r in self.runners.values():
            self._persist(r, force=True)
        await self.rest.close()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.store.close()

    # --- event plumbing ----------------------------------------------------------------------------------------
    def _guard(self, r: Runner, fn, *args):
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001
            r.errors += 1
            r.last_error = f"{type(exc).__name__}: {exc}"
            log.exception("%s policy error", r.plugin.id)
            self.incident("ERROR", r.plugin.id, f"policy error: {r.last_error}")
        self._persist(r)

    def _persist(self, r: Runner, force: bool = False):
        if r.policy and (r.policy.dirty or force):
            self.store.save_state(r.plugin.id, r.policy.to_state(), now_ms())
            r.policy.dirty = False

    def _on_bar(self, r: Runner, bar_open_ms: int):
        close_ms = bar_open_ms + MIN_MS
        self._mark_equity(r, close_ms)
        if close_ms <= self.started_ms or not r.plugin.wants_bar(bar_open_ms):
            return
        if r.busy:           # previous evaluation still running: keep only the newest bar
            r.pending_bar = bar_open_ms
            return
        asyncio.create_task(self._evaluate(r, bar_open_ms))

    async def _evaluate(self, r: Runner, bar_open_ms: int):
        r.busy = True
        try:
            hub = r.hub
            aux = hub.aux.snapshot() if (hub.needs_premium or hub.needs_oi) else None
            bars = hub.series.snapshot(last_n=r.plugin.history_minutes)
            if not len(bars) or int(bars.t[-1]) != bar_open_ms:
                return
            bars.aux = aux
            t0 = time.perf_counter()
            loop = asyncio.get_running_loop()
            decision = await loop.run_in_executor(self.pool, r.plugin.evaluate, bars)
            r.last_eval_duration_ms = (time.perf_counter() - t0) * 1000
            r.last_eval_ms = now_ms()
            r.evals += 1
            if decision is not None:
                decision["available_ms"] = r.last_eval_ms
                self._guard(r, r.policy.on_decision, decision)
        except Exception as exc:  # noqa: BLE001
            r.errors += 1
            r.last_error = f"{type(exc).__name__}: {exc}"
            log.exception("%s evaluation failed", r.plugin.id)
            self.incident("ERROR", r.plugin.id, f"evaluation failed: {r.last_error}")
        finally:
            r.busy = False
            nxt, r.pending_bar = r.pending_bar, None
            if nxt is not None and nxt > bar_open_ms:
                asyncio.create_task(self._evaluate(r, nxt))

    def _mark_equity(self, r: Runner, ts_ms: int):
        px = r.hub.last_px or r.hub.series.last_close
        eq = r.policy.equity(px)
        r.policy.wallet.mark(eq)
        self.store.mark_equity(r.plugin.id, ts_ms, eq, r.policy.wallet.cash)

    async def _timer_loop(self):
        while True:
            await asyncio.sleep(0.1)
            t = now_ms()
            for r in self.runners.values():
                self._guard(r, r.policy.on_timer, t)

    # --- views -------------------------------------------------------------------------------------------------
    def runner(self, strategy_id: str) -> Runner:
        if strategy_id not in self.runners:
            raise KeyError(strategy_id)
        return self.runners[strategy_id]
