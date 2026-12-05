import numpy as np
import pandas as pd
import pytest

from backend.app.strategies.xau_im8w.trend import HOUR, TrendModel
from backend.app.strategies.xau_im8w.trend_feed import METRICS, build_panel


def test_panel_uses_only_closed_bars_and_funding_before_close():
    start = pd.Timestamp("2026-11-01", tz="UTC")
    hours = pd.date_range(start, periods=2, freq="h")
    grid = pd.date_range(start, periods=24, freq="5min")
    hourly = pd.DataFrame({"close": [4000.0, 4100.0], "close_time": hours + HOUR - pd.Timedelta(milliseconds=1)},
                          index=hours)
    five_minute = pd.DataFrame({"open": 3990.0, "close": np.arange(24) + 3990.0}, index=grid)
    index_close = pd.Series(4000.0, index=hours)
    funding = pd.Series([0.001, 0.002], index=[start - HOUR, start + HOUR + pd.Timedelta(milliseconds=1)])
    metrics = pd.DataFrame({name: 1.0 for _, _, name, _ in METRICS}, index=grid)
    metrics.loc[grid[8:12], "sum_open_interest"] = np.nan

    panel = build_panel(hourly, five_minute, index_close, funding, metrics, start, start + HOUR)

    assert panel.index.tolist() == [start]
    assert panel.close.iloc[0] == 4000.0
    assert panel.funding_bps.iloc[0] == pytest.approx(10)
    assert panel.last15_ret_bps.iloc[0] == pytest.approx((4001 / 3990 - 1) * 1e4)
    assert pd.isna(panel.metrics_staleness_mins.iloc[0])


def test_ensemble_purges_future_labels_and_forecasts_twelve_hours():
    rng = np.random.default_rng(42)
    hours = pd.date_range("2026-11-01", periods=550, freq="h", tz="UTC")
    close = 4000 + rng.normal(size=len(hours)).cumsum()
    panel = pd.DataFrame({
        "close": close, "open": close + rng.uniform(-0.5, 0.5, len(hours)),
        "high": close + rng.uniform(1, 2, len(hours)), "low": close - 1,
        "volume": rng.uniform(1, 5, len(hours)), "quote_volume": rng.uniform(100, 500, len(hours)),
        "trade_count": rng.integers(1, 20, len(hours)), "rv_5m_1h": rng.uniform(1, 5, len(hours)),
        "last15_ret_bps": rng.normal(size=len(hours)), "index_close": close + rng.normal(size=len(hours)),
        "funding_bps": rng.normal(size=len(hours)), "sum_open_interest": rng.uniform(10, 20, len(hours)),
        "count_toptrader_long_short_ratio": rng.uniform(0.5, 2, len(hours)),
        "count_long_short_ratio": rng.uniform(0.5, 2, len(hours)),
        "sum_taker_long_short_vol_ratio": rng.uniform(0.5, 2, len(hours)), "metrics_staleness_mins": 0,
    }, index=hours)
    anchor = hours[510]
    panel.loc[anchor:, "sum_taker_long_short_vol_ratio"] = 1e6

    model = TrendModel.fit(panel, anchor)
    prediction = model.forecast(panel, anchor)

    assert model.training_rows == 510 - 168 - 12
    assert model.last_label_close_ms == int(anchor.timestamp() * 1000)
    assert model.taker_cap < 2
    assert prediction["feature_count"] == 52
    assert prediction["horizon_end_ms"] - prediction["anchor_close_ms"] == 12 * 3_600_000
    assert prediction["anchor_close_price"] == panel.loc[anchor - HOUR, "close"]
    assert prediction["p_up"] + prediction["p_down_or_flat"] == pytest.approx(1)
