"""MarketHub: one per symbol, shared by every strategy trading it.

Owns the 1m bar grid (REST warmup + WebSocket closed klines + REST gap repair), the live top of book, the last trade,
mark price / funding, and polled auxiliary series (premium index, open interest). Listeners are plain callables
invoked on the event loop thread.

Binance (2026) serves futures streams on two routes: /public (bookTicker, depth) and /market (kline, aggTrade,
markPrice). The hub keeps one connection to each, with reconnect and backoff.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from typing import Callable

import websockets

from backend.app.core.auxdata import AuxSeries
from backend.app.core.bars import BarSeries
from backend.app.core.market.binance_rest import BinanceRest

log = logging.getLogger("hub")
MIN_MS = 60_000
WS_BASE = "wss://fstream.binance.com"


def now_ms() -> int:
    return int(time.time() * 1000)


class MarketHub:
    def __init__(self, symbol: str, rest: BinanceRest, incident: Callable[[str, str, str], None]):
        self.symbol = symbol
        self.rest = rest
        self.incident = incident
        self.series = BarSeries(symbol)
        self.aux = AuxSeries()
        self.history_minutes = 0
        self.needs_premium = False
        self.needs_oi = False
        # live state
        self.bid = self.ask = None
        self.quote_ms = self.quote_recv_ms = None
        self.last_px = None
        self.last_trade_ms = None
        self.mark = None
        self.funding_rate = None
        self.next_funding_ms = None
        self.forming: dict | None = None       # current (unclosed) 1m kline
        self.ticks: deque = deque(maxlen=5000)  # (seq, ts_ms, price, qty) for live chart streaming
        self.tick_seq = 0
        # health
        self.ws_state = {"public": "disconnected", "market": "disconnected"}
        self.reconnects = 0
        self.msgs = 0
        self.last_msg_ms = None
        self.started_ms = now_ms()
        self.warm = False
        # listeners
        self.on_bar: list[Callable[[int], None]] = []
        self.on_trade: list[Callable[[float, float, bool, int], None]] = []
        self.on_funding: list[Callable[[float, float, int], None]] = []
        self._tasks: list[asyncio.Task] = []
        self._bar_lock = asyncio.Lock()

    # --- lifecycle ---------------------------------------------------------------------------------------------
    async def warmup(self):
        end = now_ms() // MIN_MS * MIN_MS            # open time of the current (unclosed) minute
        start = end - self.history_minutes * MIN_MS
        rows = await self.rest.klines(self.symbol, start, end)
        for r in rows:
            self.series.append(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]), float(r[9]))
        if self.needs_premium:
            self.aux.add_premium(await self.rest.premium_klines(self.symbol, limit=500))
        if self.needs_oi:
            self.aux.add_oi(await self.rest.open_interest_hist(self.symbol, limit=200))
        try:
            pi = await self.rest.premium_index(self.symbol)
            self.mark = float(pi["markPrice"])
            self.funding_rate = float(pi["lastFundingRate"])
            self.next_funding_ms = int(pi["nextFundingTime"])
        except Exception as exc:  # noqa: BLE001
            self.incident("WARNING", self.symbol, f"premiumIndex warmup failed: {exc}")
        try:
            bt = await self.rest.book_ticker(self.symbol)
            self.bid, self.ask = float(bt["bidPrice"]), float(bt["askPrice"])
            self.quote_ms = self.quote_recv_ms = now_ms()
        except Exception:  # noqa: BLE001
            pass
        self.last_px = self.series.last_close
        self.warm = True
        log.info("%s warm: %d bars", self.symbol, len(self.series))

    def start(self):
        """Start hub-local tasks. WebSocket streams are multiplexed across hubs by StreamMux."""
        self._tasks = [asyncio.create_task(self._watchdog())]
        if self.needs_premium or self.needs_oi:
            self._tasks.append(asyncio.create_task(self._aux_loop()))

    def streams(self) -> dict[str, list[str]]:
        s = self.symbol.lower()
        return {"public": [f"{s}@bookTicker"], "market": [f"{s}@kline_1m", f"{s}@aggTrade", f"{s}@markPrice@1s"]}

    async def stop(self):
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # --- stream events (fed by StreamMux) ---------------------------------------------------------------------
    async def _dispatch(self, d: dict):
        e = d.get("e")
        if e == "bookTicker":
            self.bid, self.ask = float(d["b"]), float(d["a"])
            self.quote_ms, self.quote_recv_ms = int(d.get("E") or d.get("T")), now_ms()
        elif e == "aggTrade":
            px, qty, ts = float(d["p"]), float(d["q"]), int(d["T"])
            self.last_px, self.last_trade_ms = px, ts
            self.tick_seq += 1
            self.ticks.append((self.tick_seq, ts, px, qty))
            for cb in self.on_trade:
                try:
                    cb(px, qty, bool(d["m"]), ts)
                except Exception as exc:  # noqa: BLE001
                    log.exception("trade listener failed")
                    self.incident("ERROR", self.symbol, f"trade listener failed: {exc}")
        elif e == "markPriceUpdate":
            self.mark = float(d["p"])
            self.funding_rate = float(d["r"]) if d.get("r") not in (None, "") else self.funding_rate
            nxt = int(d["T"]) if d.get("T") else None
            if nxt and self.next_funding_ms and nxt > self.next_funding_ms:
                asyncio.create_task(self._settle_funding(self.next_funding_ms))
            if nxt:
                self.next_funding_ms = nxt
        elif e == "kline":
            k = d["k"]
            self.forming = {"t": int(k["t"]), "o": float(k["o"]), "h": float(k["h"]), "l": float(k["l"]),
                            "c": float(k["c"]), "v": float(k["v"]), "closed": bool(k["x"])}
            if k["x"]:
                # never block the shared stream on a REST repair; _bar_lock (FIFO) keeps bar order
                asyncio.create_task(self._closed_bar(int(k["t"]), float(k["o"]), float(k["h"]), float(k["l"]),
                                                     float(k["c"]), float(k["v"]), float(k["V"])))

    async def _closed_bar(self, t, o, h, l, c, v, tbv):
        async with self._bar_lock:
            last = self.series.last_open_ms
            if last is not None and t <= last:
                return
            if last is not None and t > last + MIN_MS:
                await self._repair(last + MIN_MS, t)
            self.series.append(t, o, h, l, c, v, tbv)
        self._emit_bar(t)

    async def _repair(self, start: int, end: int):
        """Fetch closed klines for [start, end) by REST; whatever is still missing is gap-filled by BarSeries."""
        try:
            rows = await self.rest.klines(self.symbol, start, end)
            for r in rows:
                self.series.append(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]),
                                   float(r[9]))
            n = (end - start) // MIN_MS
            self.incident("WARNING", self.symbol, f"repaired {len(rows)}/{n} missing 1m bars via REST "
                                                  "(no decisions are taken on repaired bars)")
        except Exception as exc:  # noqa: BLE001
            self.incident("ERROR", self.symbol, f"bar repair failed: {exc}")

    def _emit_bar(self, t: int):
        for cb in self.on_bar:
            try:
                cb(t)
            except Exception as exc:  # noqa: BLE001
                log.exception("bar listener failed")
                self.incident("ERROR", self.symbol, f"bar listener failed: {exc}")

    async def _watchdog(self):
        """If the closed kline for a minute has not arrived 20 s after it ended, pull it by REST."""
        while True:
            await asyncio.sleep(5)
            try:
                last = self.series.last_open_ms
                if last is None:
                    continue
                due = now_ms() // MIN_MS * MIN_MS        # first minute not yet closed
                if due - (last + MIN_MS) >= MIN_MS and now_ms() - due >= 20_000:
                    rows = await self.rest.klines(self.symbol, last + MIN_MS, due)
                    if rows:
                        self.incident("WARNING", self.symbol, f"websocket kline late; pulled {len(rows)} bars by REST")
                        r = rows[-1]
                        async with self._bar_lock:
                            for x in rows[:-1]:
                                self.series.append(int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]),
                                                   float(x[5]), float(x[9]))
                        await self._closed_bar(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]),
                                               float(r[5]), float(r[9]))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.incident("WARNING", self.symbol, f"watchdog error: {exc}")

    async def _aux_loop(self):
        """Poll premium-index klines and open interest a few seconds after each minute boundary."""
        while True:
            try:
                wait = MIN_MS - now_ms() % MIN_MS + 1_500
                await asyncio.sleep(wait / 1000)
                if self.needs_premium:
                    self.aux.add_premium(await self.rest.premium_klines(self.symbol, limit=5))
                if self.needs_oi:
                    self.aux.add_oi(await self.rest.open_interest_hist(self.symbol, limit=6))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.incident("WARNING", self.symbol, f"aux poll failed: {exc}")

    async def _settle_funding(self, settle_ms: int):
        await asyncio.sleep(5)
        try:
            rows = await self.rest.funding_history(self.symbol, limit=3)
            row = next((r for r in rows if abs(int(r["fundingTime"]) - settle_ms) < 60_000), None)
            if row is None:
                self.incident("WARNING", self.symbol, f"funding settlement at {settle_ms} not found")
                return
            rate = float(row["fundingRate"])
            mark = float(row.get("markPrice") or self.mark or 0)
            for cb in self.on_funding:
                cb(rate, mark, int(row["fundingTime"]))
        except Exception as exc:  # noqa: BLE001
            self.incident("WARNING", self.symbol, f"funding fetch failed: {exc}")

    # --- views -------------------------------------------------------------------------------------------------
    def health(self) -> dict:
        n = now_ms()
        return {
            "symbol": self.symbol, "ws": dict(self.ws_state), "reconnects": self.reconnects, "messages": self.msgs,
            "bars": len(self.series), "last_bar_open_ms": self.series.last_open_ms,
            "quote_age_ms": (n - self.quote_recv_ms) if self.quote_recv_ms else None,
            "quote_latency_ms": (self.quote_recv_ms - self.quote_ms) if self.quote_ms and self.quote_recv_ms else None,
            "last_trade_age_ms": (n - self.last_trade_ms) if self.last_trade_ms else None,
            "premium_age_ms": (n - self.aux.last_prem_ms) if self.needs_premium and self.aux.last_prem_ms else None,
            "oi_age_ms": (n - self.aux.last_oi_ms) if self.needs_oi and self.aux.last_oi_ms else None,
            "needs_premium": self.needs_premium, "needs_oi": self.needs_oi, "warm": self.warm,
            "mark": self.mark, "funding_rate": self.funding_rate, "next_funding_ms": self.next_funding_ms,
        }


class StreamMux:
    """One combined connection per Binance route (/public, /market) carrying every hub's streams; messages are routed
    to the hub of their symbol. Reconnects with exponential backoff and reports state to every hub."""

    def __init__(self, hubs: dict[str, MarketHub], incident: Callable[[str, str, str], None]):
        self.hubs = {h.symbol.lower(): h for h in hubs.values()}
        self.incident = incident
        self._tasks: list[asyncio.Task] = []

    def start(self):
        for route in ("public", "market"):
            names = [n for h in self.hubs.values() for n in h.streams()[route]]
            url = f"{WS_BASE}/{route}/stream?streams={'/'.join(names)}"
            self._tasks.append(asyncio.create_task(self._loop(route, url)))

    async def stop(self):
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _state(self, route: str, state: str):
        for h in self.hubs.values():
            h.ws_state[route] = state

    async def _loop(self, route: str, url: str):
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(url, open_timeout=20, ping_interval=20, ping_timeout=20,
                                              max_queue=8192) as ws:
                    self._state(route, "connected")
                    backoff = 1.0
                    async for raw in ws:
                        msg = json.loads(raw)
                        stream = msg.get("stream", "")
                        hub = self.hubs.get(stream.split("@", 1)[0])
                        if hub is None:
                            continue
                        hub.msgs += 1
                        hub.last_msg_ms = now_ms()
                        await hub._dispatch(msg.get("data") or {})
            except asyncio.CancelledError:
                self._state(route, "stopped")
                raise
            except Exception as exc:  # noqa: BLE001
                self._state(route, "reconnecting")
                for h in self.hubs.values():
                    h.reconnects += 1
                self.incident("WARNING", "streams", f"{route} websocket dropped: {type(exc).__name__}: {exc}")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
