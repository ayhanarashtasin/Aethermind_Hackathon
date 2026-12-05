"""Performance statistics from the trade ledger and equity marks."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone

DAY_MS = 86_400_000


def trade_stats(trades: list[dict]) -> dict:
    n = len(trades)
    wins = [t for t in trades if t["net"] > 0]
    losses = [t for t in trades if t["net"] <= 0]
    gp = sum(t["net"] for t in wins)
    gl = -sum(t["net"] for t in losses)
    bps = [t["net_bp"] for t in trades]
    holds = [(t["exit_ms"] - t["entry_ms"]) / 60_000 for t in trades]
    avg_win = gp / len(wins) if wins else 0.0
    avg_loss = gl / len(losses) if losses else 0.0
    return {
        "trades": n, "wins": len(wins), "losses": len(losses),
        "win_rate": len(wins) / n if n else None,
        "profit_factor": (gp / gl) if gl > 0 else (None if not wins else float("inf")),
        "net_pnl": sum(t["net"] for t in trades),
        "gross_pnl": sum(t["gross"] for t in trades),
        "fees": sum(t["fees"] for t in trades),
        "funding": sum(t["funding"] for t in trades),
        "mean_bp": sum(bps) / n if n else None,
        "median_bp": sorted(bps)[n // 2] if n else None,
        "payoff": (avg_win / avg_loss) if avg_loss > 0 and wins else None,
        "avg_hold_min": sum(holds) / n if n else None,
        "best": max((t["net"] for t in trades), default=None),
        "worst": min((t["net"] for t in trades), default=None),
    }


def equity_stats(curve: list[dict], initial: float) -> dict:
    """Drawdown on the marked equity; Sharpe/Sortino on daily returns (annualized x sqrt(365))."""
    if not curve:
        return {"max_drawdown": 0.0, "sharpe": None, "sortino": None, "days": 0}
    peak, mdd = initial, 0.0
    daily: dict[int, float] = {}
    for p in curve:
        e = p["equity"]
        peak = max(peak, e)
        if peak > 0:
            mdd = max(mdd, 1 - e / peak)
        daily[p["ts_ms"] // DAY_MS] = e
    days = sorted(daily)
    rets, prev = [], initial
    for d in days:
        e = daily[d]
        if prev > 0:
            rets.append(e / prev - 1)
        prev = e
    sharpe = sortino = None
    if len(rets) >= 2:
        m = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
        dn = [min(r, 0.0) for r in rets]
        dsd = math.sqrt(sum(r * r for r in dn) / len(dn))
        sharpe = m / sd * math.sqrt(365) if sd > 0 else None
        sortino = m / dsd * math.sqrt(365) if dsd > 0 else None
    return {"max_drawdown": mdd, "sharpe": sharpe, "sortino": sortino, "days": len(days)}


def monthly_pnl(trades: list[dict]) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for t in trades:
        m = datetime.fromtimestamp(t["exit_ms"] / 1000, tz=timezone.utc).strftime("%Y-%m")
        out[m] += t["net"]
    return dict(sorted(out.items()))


def by_sleeve(trades: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for t in trades:
        groups[t["sleeve"] or "-"].append(t)
    rows = []
    for name, ts in groups.items():
        s = trade_stats(ts)
        rows.append({"sleeve": name, **{k: s[k] for k in ("trades", "win_rate", "profit_factor", "net_pnl",
                                                         "mean_bp", "avg_hold_min")}})
    return sorted(rows, key=lambda r: -r["net_pnl"])


def exit_reasons(trades: list[dict]) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for t in trades:
        out[t["exit_reason"]] += 1
    return dict(out)


def clean(x):
    """JSON-safe floats."""
    if isinstance(x, float):
        return None if not math.isfinite(x) else x
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, list):
        return [clean(v) for v in x]
    return x
