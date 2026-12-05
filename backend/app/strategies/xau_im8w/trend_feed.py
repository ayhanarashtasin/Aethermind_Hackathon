"""Market inputs and hourly refresh for the XAUUSDT trend forecast."""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import numpy as np
import pandas as pd

from backend.app.core.market.binance_rest import BinanceRest
from backend.app.strategies.xau_im8w.trend import HOUR, HOUR_MS, TrendModel

log = logging.getLogger(__name__)
SYMBOL = "XAUUSDT"
FIVE_MINUTES = pd.Timedelta(minutes=5)
FIVE_MINUTES_MS = 300_000
HISTORY_HOURS = 28 * 24  # Binance positioning endpoints serve only the last 30 days.
REFIT_HOURS = 14 * 24
KLINE_COLUMNS = ("open", "high", "low", "close", "volume", "close_time", "quote_volume", "trade_count",
                 "taker_buy_base_volume")
METRICS = (
    ("openInterestHist", "sumOpenInterest", "sum_open_interest", FIVE_MINUTES_MS),
    ("topLongShortAccountRatio", "longShortRatio", "count_toptrader_long_short_ratio", FIVE_MINUTES_MS),
    ("globalLongShortAccountRatio", "longShortRatio", "count_long_short_ratio", FIVE_MINUTES_MS),
    ("takerlongshortRatio", "buySellRatio", "sum_taker_long_short_vol_ratio", 0),
)


def build_panel(hourly, five_minute, index_close, funding, metrics, start, end) -> pd.DataFrame:
    """Re-create the notebook's feature inputs on the hourly UTC grid [start, end)."""
    hours = pd.date_range(start, end, freq="h", inclusive="left")
    base = hourly.reindex(hours).copy()
    # An exchange kline's close_time is the last millisecond inside the candle.
    base = base.where(base.close_time.eq(hours + HOUR - pd.Timedelta(milliseconds=1)), axis=0)

    grid = pd.date_range(start, end, freq="5min", inclusive="left")
    candles = five_minute.reindex(grid).copy()
    candles["ret_5m"] = candles.close.pct_change()
    groups = candles.groupby(grid.floor("h"))
    last15 = candles.loc[grid.minute >= 45].groupby(grid[grid.minute >= 45].floor("h"))
    complete = groups.close.count().eq(12)
    base["rv_5m_1h"] = (groups.ret_5m.std() * np.sqrt(12) * 1e4).where(complete)
    base["last15_ret_bps"] = ((last15.close.last() / last15.open.first() - 1) * 1e4).where(complete)
    base["index_close"] = index_close.reindex(hours)
    # Match the notebook's rounded funding timestamp and backward join at the candle's last millisecond.
    funding = funding.set_axis(funding.index.round("min"))
    funding = funding[~funding.index.duplicated(keep="last")].sort_index()
    base["funding_bps"] = funding.reindex(hours + HOUR - pd.Timedelta(milliseconds=1), method="ffill").to_numpy() * 1e4

    positions = metrics.reindex(grid).copy()
    positions["sum_open_interest"] = positions.sum_open_interest.where(positions.sum_open_interest > 0)
    observed = grid.to_series().where(positions.sum_open_interest.notna()).ffill()
    filled = positions.ffill(limit=3)
    hourly_positions = filled.groupby(grid.floor("h")).last()
    staleness = (grid.to_series() - observed).dt.total_seconds() / 60
    at_close = filled.iloc[11::12].notna().all(axis=1)
    hourly_positions["metrics_staleness_mins"] = staleness.loc[at_close.index].where(at_close).to_numpy()
    return base.join(hourly_positions)


def _kline_frame(rows: list[list], end_ms: int) -> pd.DataFrame:
    frame = pd.DataFrame([row[:10] for row in rows if int(row[6]) < end_ms],
                         columns=("open_time", *KLINE_COLUMNS)).set_index("open_time")
    frame.index = pd.to_datetime(frame.index, unit="ms", utc=True)
    frame["close_time"] = pd.to_datetime(frame.close_time, unit="ms", utc=True)
    return frame.astype({col: "float64" for col in KLINE_COLUMNS if col != "close_time"}).sort_index()


async def fetch_panel(rest: BinanceRest, start_ms: int, end_ms: int) -> pd.DataFrame:
    async with asyncio.TaskGroup() as tasks:
        hourly = tasks.create_task(rest.klines(SYMBOL, start_ms, end_ms, "1h"))
        five_minute = tasks.create_task(rest.klines(SYMBOL, start_ms, end_ms, "5m"))
        index_price = tasks.create_task(rest.klines(SYMBOL, start_ms, end_ms, "1h", index_price=True))
        funding = tasks.create_task(rest.funding_history(SYMBOL, limit=250))
        positioning = [tasks.create_task(rest.positioning_5m(endpoint, SYMBOL, start_ms + shift, end_ms + shift))
                       for endpoint, _, _, shift in METRICS]

    series = []
    for task, (_, field, name, shift) in zip(positioning, METRICS):
        # Positioning snapshots describe the end of the window. The taker endpoint labels it by open time.
        values = {int(row["timestamp"]) - shift: float(row[field]) for row in task.result()}
        metric = pd.Series(values, name=name, dtype=float)
        metric.index = pd.to_datetime(metric.index, unit="ms", utc=True)
        series.append(metric)
    metrics = pd.concat(series, axis=1)
    rates = {int(row["fundingTime"]): float(row["fundingRate"]) for row in funding.result()}
    rate_series = pd.Series(rates, dtype=float)
    rate_series.index = pd.to_datetime(rate_series.index, unit="ms", utc=True)
    return build_panel(_kline_frame(hourly.result(), end_ms), _kline_frame(five_minute.result(), end_ms),
                       _kline_frame(index_price.result(), end_ms).close, rate_series, metrics,
                       pd.Timestamp(start_ms, unit="ms", tz="UTC"), pd.Timestamp(end_ms, unit="ms", tz="UTC"))


def read_training_panel(root: Path, anchor: pd.Timestamp) -> pd.DataFrame:
    """Read the notebook's Parquet inputs when a local data directory is configured."""
    def read(path: str, time_column: str) -> pd.DataFrame:
        frame = pd.read_parquet(root / path)
        frame[time_column] = pd.to_datetime(frame[time_column], unit="ms", utc=True)
        return frame.set_index(time_column).sort_index()

    hourly = read("candles/XAUUSDT_1h.parquet", "open_time")
    hourly["close_time"] = pd.to_datetime(hourly.close_time, unit="ms", utc=True)
    five_min = read("candles/XAUUSDT_5m.parquet", "open_time")
    index_close = read("index_price_klines/XAUUSDT_1h.parquet", "open_time").close
    funding = read("funding_rates/XAUUSDT_funding_rates.parquet", "funding_time").funding_rate
    metrics = read("metrics/XAUUSDT_metrics.parquet", "create_time_ms")
    metrics = metrics[[name for _, _, name, _ in METRICS]]
    start = max(hourly.index.min(), pd.Timestamp("2026-01-05", tz="UTC"))
    end = min(hourly.index.max(), index_close.index.max(), five_min.index.max().floor("h"),
              metrics.index.max().floor("h")) + HOUR
    return build_panel(hourly[list(KLINE_COLUMNS)], five_min, index_close, funding, metrics, start, min(end, anchor))


class XauTrendFeed:
    def __init__(self, rest: BinanceRest, training_data: str | None = None):
        self.rest = rest
        self.training_data = Path(training_data) if training_data else None
        self.state: dict = {"status": "warming_up", "forecast": None}
        self.panel: pd.DataFrame | None = None
        self.model: TrendModel | None = None
        self.last_refit_ms = 0

    async def refresh(self, anchor_ms: int) -> None:
        anchor = pd.Timestamp(anchor_ms, unit="ms", tz="UTC")
        window_start = anchor_ms - HISTORY_HOURS * HOUR_MS
        start = window_start
        if self.panel is not None:
            last_hour = int(self.panel.index[-1].timestamp() * 1000)
            start = max(window_start, last_hour - 24 * HOUR_MS)
        latest = await fetch_panel(self.rest, start, anchor_ms)
        self.panel = latest if self.panel is None else pd.concat([self.panel.loc[:latest.index[0] - HOUR], latest])
        self.panel = self.panel.loc[pd.Timestamp(window_start, unit="ms", tz="UTC"):]

        if self.model is None or (self.training_data is None and anchor_ms - self.last_refit_ms >= REFIT_HOURS * HOUR_MS):
            training = self.panel
            if self.training_data is not None:
                training = await asyncio.to_thread(read_training_panel, self.training_data, anchor)
            self.model = await asyncio.to_thread(TrendModel.fit, training, anchor)
            self.last_refit_ms = anchor_ms
        forecast = await asyncio.to_thread(self.model.forecast, self.panel, anchor)
        forecast["training_source"] = "notebook_data" if self.training_data else "recent_binance"
        self.state = {"status": "ready", "forecast": forecast}

    async def run(self) -> None:
        while True:
            # Give Binance time to publish the previous hour's 5m positioning statistics.
            now = int(time.time() * 1000)
            anchor = (now - FIVE_MINUTES_MS) // HOUR_MS * HOUR_MS
            try:
                await self.refresh(anchor)
            except Exception as exc:
                log.warning("XAUUSDT trend update failed: %s", exc, exc_info=True)
                forecast = self.state["forecast"]
                self.state = {"status": "stale" if forecast else "unavailable", "forecast": forecast}
                await asyncio.sleep(60)
            else:
                next_update = anchor + HOUR_MS + FIVE_MINUTES_MS
                await asyncio.sleep(max(0, next_update / 1000 - time.time()))
