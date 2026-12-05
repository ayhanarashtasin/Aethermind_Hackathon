"""Final 12-hour ensemble and causal features from the XAUUSDT trend notebook."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from sklearn.ensemble import VotingClassifier

HOUR = pd.Timedelta(hours=1)
HOUR_MS = 3_600_000
HORIZON_HOURS = 12
SIGNAL_BAND = 0.55
MIN_TRAIN_ROWS = 300


def engineer_trend_features(df: pd.DataFrame, taker_cap: float | None = None) -> pd.DataFrame:
    """Engineer 6 EDA-backed causal feature groups for market-trend prediction."""
    f = pd.DataFrame(index=df.index)
    close = df["close"]
    vol = df["volume"]
    ret_1h = close.pct_change()
    vol24 = ret_1h.rolling(24).std().replace(0, np.nan)

    # Group 1: Multi-horizon trend & trend quality
    for h in [4, 12, 24, 72, 168]:
        f[f"ret_{h}h_z24"] = close.pct_change(h) / (vol24 * np.sqrt(h))
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema24 = close.ewm(span=24, adjust=False).mean()
    ema48 = close.ewm(span=48, adjust=False).mean()
    ema168 = close.ewm(span=168, adjust=False).mean()
    f["ema_dist_12"] = (close - ema12) / (close * vol24)
    f["ema_dist_48"] = (close - ema48) / (close * vol24)
    f["ema_dist_168"] = (close - ema168) / (close * vol24)
    f["ema_spread_12_48"] = (ema12 - ema48) / (close * vol24)
    f["ema_spread_24_168"] = (ema24 - ema168) / (close * vol24)
    f["ema_slope_24_6h"] = (ema24 - ema24.shift(6)) / (close * vol24)

    abs_step = close.diff().abs()
    for n in [12, 24, 48]:
        f[f"eff_ratio_{n}"] = (close - close.shift(n)).abs() / abs_step.rolling(n).sum().replace(0, np.nan)
    for n in [24, 72, 168]:
        lo = df["low"].rolling(n).min()
        hi = df["high"].rolling(n).max()
        f[f"donchian_pos_{n}"] = (close - lo) / (hi - lo).replace(0, np.nan)

    # Group 2: Volatility regime & activity surge
    f["vol_6_48_ratio"] = ret_1h.rolling(6).std() / ret_1h.rolling(48).std().replace(0, np.nan)
    f["vol_24_168_ratio"] = vol24 / ret_1h.rolling(168).std().replace(0, np.nan)
    f["rv_5m_1h"] = df["rv_5m_1h"]
    f["rv_ratio_24"] = df["rv_5m_1h"] / (vol24 * 1e4)
    f["rel_volume_24h"] = vol / vol.shift(1).rolling(24).mean().replace(0, np.nan)
    f["rel_volume_168h"] = vol / vol.shift(1).rolling(168).mean().replace(0, np.nan)
    avg_tr_sz = df["quote_volume"] / df["trade_count"].replace(0, np.nan)
    f["avg_trade_size_rel24"] = avg_tr_sz / avg_tr_sz.shift(1).rolling(24).mean().replace(0, np.nan)

    # Group 3: Short-term pullback / entry timing
    rng = (df["high"] - df["low"]).replace(0, np.nan)
    f["ret_1h_z24"] = ret_1h / vol24
    f["close_loc"] = (close - df["low"]) / rng
    f["body_ratio"] = (close - df["open"]) / rng
    f["last15_ret_bps"] = df["last15_ret_bps"]
    f["trend_pullback_3h"] = np.sign(ema24 - ema168) * (-close.pct_change(3) / (vol24 * np.sqrt(3)))

    # Group 4: TradFi session & weekend-aware (using hourly ret_1h before masking weekends)
    hr = df.index.hour
    dow = df.index.day_of_week
    is_wknd = ((dow == 4) & (hr >= 22)) | (dow == 5) | ((dow == 6) & (hr < 22))
    f["hour_sin"] = np.sin(2 * np.pi * hr / 24.0)
    f["hour_cos"] = np.cos(2 * np.pi * hr / 24.0)
    f["dow_sin"] = np.sin(2 * np.pi * dow / 7.0)
    f["dow_cos"] = np.cos(2 * np.pi * dow / 7.0)
    f["is_weekend"] = is_wknd.astype(float)
    f["is_london_ny_overlap"] = ((~is_wknd) & (hr >= 13) & (hr <= 16)).astype(float)
    f["is_comex_active"] = ((~is_wknd) & (hr >= 13) & (hr <= 19)).astype(float)
    same_hr_med = df.groupby(hr)["volume"].transform(lambda s: s.shift(1).rolling(14, min_periods=5).median())
    f["same_hour_rel_vol_14d"] = vol / same_hr_med.replace(0, np.nan)
    wkdy_vol = ret_1h.loc[~is_wknd].rolling(24).std() * 1e4
    f["weekday_vol_24h_bps"] = wkdy_vol.reindex(df.index).ffill()

    # Group 5: Perpetual basis & funding pressure
    basis_bps = (close / df["index_close"] - 1.0) * 1e4
    f["basis_bps"] = basis_bps
    f["basis_z7d"] = (basis_bps - basis_bps.rolling(168).mean()) / basis_bps.rolling(168).std().replace(0, np.nan)
    f["basis_chg_1h_bps"] = basis_bps.diff()
    f["basis_chg_4h_bps"] = basis_bps.diff(4)
    f["funding_bps"] = df["funding_bps"]
    f["funding_cum_24h_bps"] = df["funding_bps"].rolling(24).sum()
    f["funding_cum_72h_bps"] = df["funding_bps"].rolling(72).sum()

    # Group 6: Open interest & positioning confirmation
    oi = df["sum_open_interest"]
    oi_chg_4h = oi.pct_change(4, fill_method=None)
    oi_chg_24h = oi.pct_change(24, fill_method=None)
    f["oi_chg_4h"] = oi_chg_4h
    f["oi_chg_24h"] = oi_chg_24h
    f["oi_z7d"] = (oi - oi.rolling(168).mean()) / oi.rolling(168).std().replace(0, np.nan)
    f["oi_price_confirm_4h"] = np.sign(close.pct_change(4)) * oi_chg_4h
    f["oi_price_confirm_24h"] = np.sign(close.pct_change(24)) * oi_chg_24h
    raw_ls_spread = np.log(df["count_toptrader_long_short_ratio"] / df["count_long_short_ratio"])
    f["top_vs_global_ls_z7d"] = (raw_ls_spread - raw_ls_spread.rolling(168).mean()) / raw_ls_spread.rolling(168).std().replace(0, np.nan)
    taker_ratio = df["sum_taker_long_short_vol_ratio"].clip(lower=1e-4, upper=taker_cap)
    f["taker_ls_ewm_12h"] = np.log(taker_ratio).ewm(span=12, adjust=False).mean()
    return f


RF_PARAMS = dict(n_estimators=400, max_depth=5, min_samples_leaf=100, max_features=0.35, random_state=42, n_jobs=2)
HGB_PARAMS = dict(max_depth=3, learning_rate=0.03, max_iter=120, min_samples_leaf=80, l2_regularization=5.0, random_state=42)
LGB_PARAMS = dict(
    n_estimators=150, learning_rate=0.02, num_leaves=7, max_depth=3, min_child_samples=120,
    reg_lambda=10.0, colsample_bytree=0.6, subsample=0.8, subsample_freq=1, random_state=42, n_jobs=2, verbosity=-1,
)


def make_trend_ensemble() -> VotingClassifier:
    from lightgbm import LGBMClassifier
    from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier, VotingClassifier

    return VotingClassifier(
        estimators=[
            ("rf", RandomForestClassifier(**RF_PARAMS)),
            ("hgb", HistGradientBoostingClassifier(**HGB_PARAMS)),
            ("lgb", LGBMClassifier(**LGB_PARAMS)),
        ],
        voting="soft",
        weights=[0.50, 0.25, 0.25],
    )


@dataclass(frozen=True)
class TrendModel:
    estimator: VotingClassifier
    columns: list[str]
    taker_cap: float
    training_rows: int
    last_label_close_ms: int

    @classmethod
    def fit(cls, panel: pd.DataFrame, anchor: pd.Timestamp) -> TrendModel:
        from threadpoolctl import threadpool_limits

        history = panel.loc[panel.index + HOUR <= anchor]
        # The panel is a regular UTC grid. A missing future close leaves its label unknown.
        target = history.close.shift(-HORIZON_HOURS) / history.close - 1
        raw = engineer_trend_features(history)
        labeled = raw.index[np.isfinite(raw).all(axis=1) & np.isfinite(target)]
        if len(labeled) < MIN_TRAIN_ROWS or (target.loc[labeled] > 0).nunique() < 2:
            raise ValueError(f"need at least {MIN_TRAIN_ROWS} complete training hours and both target classes")
        cap = float(history.loc[:labeled[-1], "sum_taker_long_short_vol_ratio"].quantile(0.999))
        training = engineer_trend_features(history, cap).loc[labeled]
        training = training.loc[:, training.nunique() > 1]
        with threadpool_limits(limits=2, user_api="openmp"):
            estimator = make_trend_ensemble().fit(training, (target.loc[labeled] > 0).astype(int))
        maturity = labeled[-1] + (HORIZON_HOURS + 1) * HOUR
        return cls(estimator, training.columns.tolist(), cap, len(training), int(maturity.timestamp() * 1000))

    def forecast(self, panel: pd.DataFrame, anchor: pd.Timestamp) -> dict:
        from threadpoolctl import threadpool_limits

        hour_open = anchor - HOUR
        history = panel.loc[:hour_open]
        if history.empty or history.index[-1] != hour_open or not np.isfinite(history.close.iloc[-1]):
            raise ValueError("latest closed hourly candle is missing")
        if not history.metrics_staleness_mins.iloc[-1] <= 15:
            raise ValueError("latest closed hour is missing fresh positioning inputs")
        features = engineer_trend_features(history, self.taker_cap)[self.columns].iloc[[-1]]
        if not np.isfinite(features).all(axis=None):
            raise ValueError("latest closed hour has incomplete trend features")
        with threadpool_limits(limits=2, user_api="openmp"):
            p_up = float(self.estimator.predict_proba(features)[0, 1])
        p_down = 1.0 - p_up
        signal = "UPTREND" if p_up >= SIGNAL_BAND else "DOWNTREND" if p_down >= SIGNAL_BAND else "NEUTRAL"
        close_ms = int(anchor.timestamp() * 1000)
        return {"anchor_close_ms": close_ms, "horizon_end_ms": close_ms + HORIZON_HOURS * HOUR_MS,
                "anchor_close_price": float(history.close.iloc[-1]), "signal": signal,
                "p_up": p_up, "p_down_or_flat": p_down, "training_rows": self.training_rows,
                "feature_count": len(self.columns), "last_label_close_ms": self.last_label_close_ms}
