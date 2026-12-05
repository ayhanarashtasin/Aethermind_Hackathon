"""Public Binance USD-M REST endpoints (no credentials)."""
from __future__ import annotations

import asyncio

import httpx

BASE = "https://fapi.binance.com"
MIN_MS = 60_000


class BinanceRest:
    def __init__(self, base: str = BASE, timeout: float = 15.0):
        self.client = httpx.AsyncClient(base_url=base, timeout=timeout, headers={"User-Agent": "trading-dashboard/1.0"})

    async def close(self):
        await self.client.aclose()

    async def _get(self, path: str, params: dict | None = None, retries: int = 4):
        delay = 1.0
        for attempt in range(retries):
            try:
                r = await self.client.get(path, params=params)
                if r.status_code in (418, 429):
                    wait = float(r.headers.get("Retry-After", delay * 5))
                    await asyncio.sleep(wait)
                    continue
                r.raise_for_status()
                return r.json()
            except (httpx.TransportError, httpx.HTTPStatusError):
                if attempt == retries - 1:
                    raise
                await asyncio.sleep(delay)
                delay *= 2
        raise RuntimeError(f"GET {path} failed after {retries} attempts")

    async def exchange_info(self) -> dict:
        return await self._get("/fapi/v1/exchangeInfo")

    async def klines(self, symbol: str, start_ms: int, end_ms: int, interval: str = "1m", *,
                     index_price: bool = False) -> list[list]:
        """Fetch klines with open_time in [start_ms, end_ms)."""
        path = "/fapi/v1/indexPriceKlines" if index_price else "/fapi/v1/klines"
        market_param = "pair" if index_price else "symbol"
        out: list[list] = []
        cur = start_ms
        while cur < end_ms:
            rows = await self._get(path, {market_param: symbol, "interval": interval, "startTime": cur,
                                          "endTime": end_ms - 1, "limit": 1500})
            if not rows:
                break
            out.extend(rows)
            nxt = int(rows[-1][0]) + 1
            if nxt <= cur:
                break
            cur = nxt
            if len(rows) < 1500:
                break
        return [r for r in out if int(r[0]) < end_ms]

    async def positioning_5m(self, endpoint: str, symbol: str, start_ms: int, end_ms: int) -> list[dict]:
        """Read 5m positioning snapshots with timestamps in [start_ms, end_ms)."""
        rows = []
        for start in range(start_ms, end_ms, 500 * 5 * MIN_MS):
            end = min(start + 500 * 5 * MIN_MS, end_ms)
            batch = await self._get(f"/futures/data/{endpoint}", {"symbol": symbol, "period": "5m",
                                                                  "startTime": start, "endTime": end - 1,
                                                                  "limit": 500})
            rows.extend(row for row in batch if start <= int(row["timestamp"]) < end)
        return rows

    async def premium_klines(self, symbol: str, limit: int = 10) -> list[tuple[int, float]]:
        rows = await self._get("/fapi/v1/premiumIndexKlines", {"symbol": symbol, "interval": "1m", "limit": limit})
        return [(int(r[0]), float(r[4])) for r in rows]

    async def open_interest_hist(self, symbol: str, limit: int = 60) -> list[tuple[int, float]]:
        rows = await self._get("/futures/data/openInterestHist", {"symbol": symbol, "period": "5m", "limit": limit})
        return [(int(r["timestamp"]), float(r["sumOpenInterest"])) for r in rows]

    async def funding_history(self, symbol: str, limit: int = 3) -> list[dict]:
        return await self._get("/fapi/v1/fundingRate", {"symbol": symbol, "limit": limit})

    async def premium_index(self, symbol: str) -> dict:
        return await self._get("/fapi/v1/premiumIndex", {"symbol": symbol})

    async def book_ticker(self, symbol: str) -> dict:
        return await self._get("/fapi/v1/ticker/bookTicker", {"symbol": symbol})
