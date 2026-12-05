"""P&L analytics over any selection of strategies / tickers, bucketed by day, week, month or year (UTC).

Realized P&L is booked on each trade's exit time; a trade's net already includes its fees and funding. Equity-based
figures (return, drawdown, Sharpe) use the marked equity of the selected strategies summed together, so open-position
P&L is reflected there. Everything here is generic: any new strategy or ticker appears without code changes.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from backend.app.core import metrics as M

DAY_MS = 86_400_000
MIN_MS = 60_000
PERIODS = ("day", "week", "month", "year")
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


# --- period buckets ---------------------------------------------------------------------------------------------
def period_start(ms: int, period: str) -> datetime:
    d = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    d = d.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day":
        return d
    if period == "week":                       # ISO week, Monday start
        return d - timedelta(days=d.weekday())
    if period == "month":
        return d.replace(day=1)
    if period == "year":
        return d.replace(month=1, day=1)
    raise ValueError(f"period must be one of {PERIODS}")


def next_period(d: datetime, period: str) -> datetime:
    if period == "day":
        return d + timedelta(days=1)
    if period == "week":
        return d + timedelta(days=7)
    if period == "month":
        return d.replace(year=d.year + (d.month == 12), month=d.month % 12 + 1)
    return d.replace(year=d.year + 1)


def period_label(d: datetime, period: str) -> str:
    if period == "day":
        return d.strftime("%Y-%m-%d")
    if period == "week":
        y, w, _ = d.isocalendar()
        return f"{y}-W{w:02d}"
    if period == "month":
        return d.strftime("%Y-%m")
    return d.strftime("%Y")


# --- aggregation helpers ----------------------------------------------------------------------------------------
def _group(trades: list[dict], key) -> list[dict]:
    groups: dict = defaultdict(list)
    for t in trades:
        groups[key(t)].append(t)
    rows = []
    for k, ts in groups.items():
        s = M.trade_stats(ts)
        rows.append({"key": k, "trades": s["trades"], "wins": s["wins"], "losses": s["losses"],
                     "win_rate": s["win_rate"], "profit_factor": s["profit_factor"], "net": s["net_pnl"],
                     "gross": s["gross_pnl"], "fees": s["fees"], "funding": s["funding"], "mean_bp": s["mean_bp"],
                     "avg_hold_min": s["avg_hold_min"]})
    return sorted(rows, key=lambda r: -r["net"])


def _streaks(trades: list[dict]) -> tuple[int, int]:
    best_w = best_l = cur_w = cur_l = 0
    for t in trades:
        if t["net"] > 0:
            cur_w, cur_l = cur_w + 1, 0
        else:
            cur_l, cur_w = cur_l + 1, 0
        best_w, best_l = max(best_w, cur_w), max(best_l, cur_l)
    return best_w, best_l


def _combined_equity(store, runners, every_ms: int = 5 * MIN_MS, max_points: int = 2500) -> list[dict]:
    """Sum of the selected strategies' marked equity, forward-filled on a common time grid."""
    curves = {}
    for r in runners:
        curves[r.plugin.id] = {p["ts_ms"] // every_ms * every_ms: p["equity"]
                               for p in store.equity_curve(r.plugin.id, every_ms=every_ms)}
    grid = sorted({t for c in curves.values() for t in c})
    if not grid:
        return []
    last = {r.plugin.id: r.policy.wallet.initial for r in runners}
    out = []
    for t in grid:
        for sid, c in curves.items():
            if t in c:
                last[sid] = c[t]
        out.append({"t": t, "equity": sum(last.values())})
    if len(out) > max_points:
        step = math.ceil(len(out) / max_points)
        out = out[::step] + ([out[-1]] if (len(out) - 1) % step else [])
    peak = -math.inf
    for p in out:
        peak = max(peak, p["equity"])
        p["drawdown"] = p["equity"] / peak - 1 if peak > 0 else 0.0
    return out


# --- main entry -------------------------------------------------------------------------------------------------
def build(eng, strategy: str = "all", symbol: str = "all", period: str = "day", now_ms: int | None = None) -> dict:
    if period not in PERIODS:
        raise ValueError(f"period must be one of {PERIODS}")
    all_runners = list(eng.runners.values())
    runners = [r for r in all_runners if strategy in ("all", r.plugin.id) and symbol in ("all", r.plugin.symbol)]
    meta = {r.plugin.id: r.plugin for r in all_runners}
    ids = {r.plugin.id for r in runners}
    trades = [t for t in eng.store.trades() if t["strategy_id"] in ids]
    for t in trades:
        p = meta[t["strategy_id"]]
        t["symbol"], t["strategy_name"] = p.symbol, p.name
    trades.sort(key=lambda t: t["exit_ms"])

    capital = sum(r.policy.wallet.initial for r in runners)
    equity_now = sum(r.policy.equity(r.hub.last_px or r.hub.series.last_close) for r in runners)
    unrealized = sum(r.policy.unrealized(r.hub.last_px or r.hub.series.last_close) for r in runners)
    open_pos = sum(len(r.policy.positions()) for r in runners)

    # periods (continuous from the first to the last period with a trade)
    buckets: dict[datetime, list[dict]] = defaultdict(list)
    for t in trades:
        buckets[period_start(t["exit_ms"], period)].append(t)
    periods = []
    if buckets:
        d, end = min(buckets), max(buckets)
        cum = 0.0
        n = 0
        while d <= end and n < 2000:
            ts = buckets.get(d, [])
            s = M.trade_stats(ts)
            base = capital + cum
            net = s["net_pnl"]
            cum += net
            periods.append({"key": period_label(d, period), "start_ms": int(d.timestamp() * 1000),
                            "trades": s["trades"], "wins": s["wins"], "losses": s["losses"], "win_rate": s["win_rate"],
                            "gross": s["gross_pnl"], "fees": s["fees"], "funding": s["funding"], "net": net,
                            "cum_net": cum, "return_pct": net / base if base > 0 else None,
                            "best": s["best"], "worst": s["worst"]})
            d = next_period(d, period)
            n += 1

    # daily calendar (always day-wise, last 18 weeks)
    daily: dict[str, float] = defaultdict(float)
    daily_n: dict[str, int] = defaultdict(int)
    for t in trades:
        k = period_label(period_start(t["exit_ms"], "day"), "day")
        daily[k] += t["net"]
        daily_n[k] += 1
    day_values = list(daily.values())

    s = M.trade_stats(trades)
    wins = [t["net"] for t in trades if t["net"] > 0]
    losses = [t["net"] for t in trades if t["net"] <= 0]
    best_w, best_l = _streaks(trades)
    curve = _combined_equity(eng.store, runners)
    es = M.equity_stats([{"ts_ms": p["t"], "equity": p["equity"]} for p in curve], capital) if curve else \
        {"max_drawdown": 0.0, "sharpe": None, "sortino": None, "days": 0}
    longs = [t for t in trades if t["side"] == "LONG"]
    shorts = [t for t in trades if t["side"] == "SHORT"]

    summary = {
        "capital": capital, "equity": equity_now, "unrealized": unrealized, "open_positions": open_pos,
        "total_return": equity_now / capital - 1 if capital else 0.0,
        "net": s["net_pnl"], "gross": s["gross_pnl"], "fees": s["fees"], "funding": s["funding"],
        "trades": s["trades"], "wins": s["wins"], "losses": s["losses"], "win_rate": s["win_rate"],
        "profit_factor": s["profit_factor"], "expectancy": s["net_pnl"] / s["trades"] if s["trades"] else None,
        "mean_bp": s["mean_bp"], "avg_win": sum(wins) / len(wins) if wins else None,
        "avg_loss": sum(losses) / len(losses) if losses else None, "payoff": s["payoff"],
        "best_trade": s["best"], "worst_trade": s["worst"], "max_win_streak": best_w, "max_loss_streak": best_l,
        "avg_hold_min": s["avg_hold_min"], "max_drawdown": es["max_drawdown"],
        "current_drawdown": curve[-1]["drawdown"] if curve else 0.0, "sharpe": es["sharpe"], "sortino": es["sortino"],
        "best_day": max(day_values) if day_values else None, "worst_day": min(day_values) if day_values else None,
        "green_days": sum(1 for v in day_values if v > 0), "red_days": sum(1 for v in day_values if v < 0),
        "long_trades": len(longs), "long_net": sum(t["net"] for t in longs),
        "short_trades": len(shorts), "short_net": sum(t["net"] for t in shorts),
        "first_trade_ms": trades[0]["entry_ms"] if trades else None,
    }

    by_strategy = []
    for r in runners:
        ts = [t for t in trades if t["strategy_id"] == r.plugin.id]
        st = M.trade_stats(ts)
        px = r.hub.last_px or r.hub.series.last_close
        eq = r.policy.equity(px)
        dd = M.equity_stats(eng.store.equity_curve(r.plugin.id, every_ms=5 * MIN_MS), r.policy.wallet.initial)
        by_strategy.append({"id": r.plugin.id, "name": r.plugin.name, "symbol": r.plugin.symbol,
                            "capital": r.policy.wallet.initial, "equity": eq,
                            "return": eq / r.policy.wallet.initial - 1 if r.policy.wallet.initial else 0.0,
                            "trades": st["trades"], "win_rate": st["win_rate"], "profit_factor": st["profit_factor"],
                            "net": st["net_pnl"], "fees": st["fees"], "max_drawdown": max(r.policy.wallet.max_drawdown, dd["max_drawdown"]),
                            "open_positions": len(r.policy.positions()), "unrealized": r.policy.unrealized(px)})

    hours = {h: {"key": f"{h:02d}:00", "trades": 0, "net": 0.0} for h in range(24)}
    wdays = {i: {"key": WEEKDAYS[i], "trades": 0, "net": 0.0} for i in range(7)}
    for t in trades:
        d = datetime.fromtimestamp(t["entry_ms"] / 1000, tz=timezone.utc)
        hours[d.hour]["trades"] += 1
        hours[d.hour]["net"] += t["net"]
        wdays[d.weekday()]["trades"] += 1
        wdays[d.weekday()]["net"] += t["net"]

    details = None
    if len(runners) == 1:
        r = runners[0]
        details = {"info": r.plugin.info(), "policy": r.policy.describe()}

    return M.clean({
        "filters": {"strategy": strategy, "symbol": symbol, "period": period,
                    "strategies": [{"id": r.plugin.id, "name": r.plugin.name, "symbol": r.plugin.symbol}
                                   for r in all_runners],
                    "symbols": sorted({r.plugin.symbol for r in all_runners})},
        "summary": summary,
        "periods": periods,
        "calendar": [{"day": k, "net": v, "trades": daily_n[k]} for k, v in sorted(daily.items())],
        "equity": curve,
        "by_strategy": by_strategy,
        "by_symbol": _group(trades, lambda t: t["symbol"]),
        "by_sleeve": _group(trades, lambda t: f"{t['strategy_id']} · {t['sleeve'] or '-'}"),
        "by_side": _group(trades, lambda t: t["side"]),
        "by_exit": _group(trades, lambda t: t["exit_reason"]),
        "by_hour": list(hours.values()),
        "by_weekday": list(wdays.values()),
        "details": details,
        "now_ms": now_ms,
    })
