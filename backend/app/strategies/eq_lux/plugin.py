"""Plug-ins for the LuxAlgo equity-perp sleeve portfolios (AAPLUSDT / GOOGLUSDT research waves).

All three share the eq_lux feature library and the TakerSleeves execution policy; each has its own setup list, signal
rules, live sleeve selection, sizing and research record.
"""
from __future__ import annotations

from backend.app.core.bars import Bars
from backend.app.core.execution.policies.base import PolicyContext
from backend.app.core.execution.policies.taker_sleeves import SleeveConfig, TakerSleevesPolicy
from backend.app.core.execution.wallet import Wallet
from backend.app.core.plugin import StrategyPlugin, register
from backend.app.strategies.eq_lux import aapl_lux_eq_mr_signals as MR
from backend.app.strategies.eq_lux import aapl_lux_eq_omni_signals as OMNI
from backend.app.strategies.eq_lux import googl_lux_eq_v3_signals as V3


class LuxSleevePlugin(StrategyPlugin):
    setups: list[str] = []
    build_signals = None
    default_selected: list[int] = []
    fraction = 1.0
    max_leverage = 3.0
    cooldown_bars_after_stop = 0

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.selected = list(cfg.get("sleeves", self.default_selected))
        bad = [i for i in self.selected if not 0 <= i < len(self.setups)]
        if bad:
            raise ValueError(f"{self.id}: unknown sleeve ids {bad}")
        self.fraction = float(cfg.get("fraction", self.fraction))
        self.max_leverage = float(cfg.get("max_leverage", self.max_leverage))
        self.cooldown_bars_after_stop = int(cfg.get("cooldown_bars_after_stop", self.cooldown_bars_after_stop))
        if not self.selected:
            self.warnings.append("No sleeves selected: this strategy will not trade.")

    def evaluate(self, bars: Bars) -> dict | None:
        n = len(bars)
        if n < self.min_bars:
            return None
        i = n - 1
        sleeves = {}
        for idx in self.selected:
            setup = self.setups[idx]
            sleeves[setup] = type(self).build_signals(bars, setup).at(i)
        return {"bar_open_ms": int(bars.t[i]), "bar_close_ms": int(bars.close_ms[i]), "close": float(bars.c[i]),
                "gap": bool(bars.gap[i]), "sleeves": sleeves}

    def make_policy(self, ctx: PolicyContext, wallet: Wallet) -> TakerSleevesPolicy:
        return TakerSleevesPolicy(ctx, wallet, SleeveConfig(
            setups=list(self.setups), selected=self.selected, fraction=self.fraction,
            max_leverage=self.max_leverage, cooldown_bars_after_stop=self.cooldown_bars_after_stop,
            min_bars=self.min_bars))

    def info(self) -> dict:
        d = super().info()
        d.update(sleeves=[{"id": i, "name": self.setups[i]} for i in self.selected],
                 all_setups=list(self.setups), fraction=self.fraction, max_leverage=self.max_leverage,
                 cooldown_bars_after_stop=self.cooldown_bars_after_stop)
        return d


@register("aapl_lux_eq_omni")
class AaplLuxEqOmni(LuxSleevePlugin):
    id, name, symbol, order_prefix = "aapl_lux_eq_omni", "AAPL Lux EQ Omni (Wave 2)", "AAPLUSDT", "AOMNI"
    description = ("16 up50-gated LuxAlgo & microstructure long sleeves (CCI, Z-score, RSI2/3/6, VWAP-Z, taker delta, "
                   "basis discount, NY 07:00 open) with catastrophe stops and taker ATR targets.")
    setups = OMNI.AAPL_OMNI_SETUPS
    build_signals = staticmethod(OMNI.build_signals)
    default_selected = [0, 3, 2, 4, 5, 9, 7, 14, 10, 12, 15, 13]       # research fold 8 chosen_variants
    fraction, max_leverage, cooldown_bars_after_stop = 3.0, 3.5, 60
    min_bars = 11 * 1440
    needs_premium = True
    research_status = "REJECTED"
    research = {
        "run_id": "20261205_aapl_lux_eq_omni_fda92b7e", "oos_window": "2026-05-17 .. 2026-10-26",
        "oos_trades": 583, "mean_bp": 26.10, "median_bp": 53.72, "win_rate": 0.654, "profit_factor": 2.19,
        "net_return": 0.465, "max_drawdown": 0.078, "sharpe": 4.20, "sortino": 4.18,
        "failed_gates": ["deflated_sharpe", "pbo", "max_month_share"],
        "monthly": {"2026-05": 872, "2026-06": 404, "2026-07": 2366, "2026-08": 231, "2026-09": 313, "2026-10": 461},
        "initial_capital": 10000,
    }


@register("aapl_lux_eq_mr")
class AaplLuxEqMr(LuxSleevePlugin):
    id, name, symbol, order_prefix = "aapl_lux_eq_mr", "AAPL Lux EQ Mean-Reversion (Wave 1A)", "AAPLUSDT", "AMR"
    description = ("10 LuxAlgo mean-reversion & trend-pullback long sleeves (RSI2/3/6, Z-score, Keltner, adaptive "
                   "spectral filter) on 20m-60m closes with wide catastrophe stops.")
    setups = MR.FAMILY_MR_SETUPS
    build_signals = staticmethod(MR.build_signals)
    default_selected = [0, 8, 4]                                        # research fold 7 chosen_variants
    fraction, max_leverage, cooldown_bars_after_stop = 1.5, 2.5, 0
    min_bars = 14 * 1440
    research_status = "RESEARCH_ONLY"
    research = {
        "run_id": "20261204_aapl_lux_eq_mr_651cdc30", "oos_window": "2026-05-28 .. 2026-10-26",
        "oos_trades": 217, "mean_bp": 8.80, "median_bp": 4.78, "win_rate": 0.562, "profit_factor": 1.44,
        "net_return": 0.043, "max_drawdown": 0.095, "sharpe": 1.00, "sortino": 0.80,
        "failed_gates": ["min_oos_trades", "bootstrap_ci95_lower_bp", "stress_positive", "deflated_sharpe", "pbo",
                         "fold_positive_share", "max_month_share"],
        "monthly": {"2026-05": 74, "2026-06": 198, "2026-07": 1025, "2026-08": -209, "2026-09": -354,
                    "2026-10": -303},
        "initial_capital": 10000,
    }


@register("googl_lux_eq_v3")
class GooglLuxEqV3(LuxSleevePlugin):
    id, name, symbol, order_prefix = "googl_lux_eq_v3", "GOOGL Lux EQ v3 (Wave 3)", "GOOGLUSDT", "GV3"
    description = ("14 regime-adaptive sleeves: vol-gated bidirectional CCI/MFI/Z20, NY-afternoon overextension "
                   "shorts, NY 09:00 open long and OI-deleveraging long.")
    setups = V3.GOOGL_W3_SETUPS
    build_signals = staticmethod(V3.build_signals)
    default_selected = [13, 6, 1, 8]                                    # research fold 7 (fold 8 selected none)
    fraction, max_leverage, cooldown_bars_after_stop = 2.2, 3.0, 60
    min_bars = 11 * 1440
    needs_oi = True
    research_status = "RESEARCH_ONLY"
    # Note: research fold 8 (latest) selected no sleeves; the live default uses fold 7 [13, 6, 1, 8].
    research = {
        "run_id": "20261205_googl_lux_eq_v3_f03d3936", "oos_window": "2026-05-11 .. 2026-10-26",
        "oos_trades": 332, "mean_bp": 20.82, "median_bp": 22.41, "win_rate": 0.578, "profit_factor": 1.53,
        "net_return": 0.120, "max_drawdown": 0.101, "sharpe": 1.57, "sortino": 1.69,
        "failed_gates": ["min_oos_trades", "bootstrap_ci95_lower_bp", "deflated_sharpe", "pbo",
                         "fold_positive_share", "max_month_share"],
        "monthly": {"2026-05": -373, "2026-06": 1219, "2026-07": 1173, "2026-08": 112, "2026-09": -361,
                    "2026-10": -565},
        "initial_capital": 10000,
    }
