"""Read-only JSON API for the dashboard."""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect

from backend.app.core import metrics as M

router = APIRouter(prefix="/api")
MIN_MS = 60_000
DAY_MS = 86_400_000
TF_MIN = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240}


def _engine(request: Request):
    eng = request.app.state.engine
    if eng is None or not eng.ready:
        raise HTTPException(503, "engine warming up")
    return eng


def _runner(eng, sid: str):
    try:
        return eng.runner(sid)
    except KeyError:
        raise HTTPException(404, f"unknown strategy {sid}") from None


def _now() -> int:
    return int(time.time() * 1000)


def _account(r, eng) -> dict:
    pol, w = r.policy, r.policy.wallet
    px = r.hub.last_px or r.hub.series.last_close
    trades = eng.store.trades(r.plugin.id)
    st = M.trade_stats(trades)
    eq = pol.equity(px)
    curve = eng.store.equity_curve(r.plugin.id)
    es = M.equity_stats(curve, w.initial)
    return {
        "initial": w.initial, "equity": eq, "wallet": w.cash, "unrealized": pol.unrealized(px),
        "total_return": eq / w.initial - 1 if w.initial else 0.0, "realized_net": st["net_pnl"],
        "fees": w.fees, "funding": w.funding, "wins": st["wins"], "losses": st["losses"],
        "closed_trades": st["trades"], "win_rate": st["win_rate"], "profit_factor": st["profit_factor"],
        "max_drawdown": max(es["max_drawdown"], w.max_drawdown), "mean_bp": st["mean_bp"],
        "exposure": pol.exposure(px), "leverage": pol.exposure(px) / eq if eq > 0 else 0.0,
    }


def _position(r) -> dict:
    pos = r.policy.positions()
    px = r.hub.last_px or r.hub.series.last_close
    net = sum(p["side"] * p["qty"] for p in pos)
    gross_qty = sum(p["qty"] for p in pos)
    avg = (sum(p["qty"] * p["entry_px"] for p in pos) / gross_qty) if gross_qty else 0.0
    for p in pos:
        p["unrealized"] = p["side"] * p["qty"] * ((px or p["entry_px"]) - p["entry_px"])
    return {"net_qty": net, "avg_entry": avg, "unrealized": sum(p["unrealized"] for p in pos),
            "notional": sum(p["qty"] * (px or p["entry_px"]) for p in pos),
            "side": "LONG" if net > 0 else ("SHORT" if net < 0 else "FLAT"),
            "positions": pos, "working": r.policy.working_orders()}


def _next_close(r) -> int:
    n = _now()
    step = 5 * MIN_MS if r.plugin.timeframe == "5m" else MIN_MS
    return (n // step + 1) * step


def _summary(r, eng) -> dict:
    a = _account(r, eng)
    p = _position(r)
    return {**r.plugin.info(), "equity": a["equity"], "total_return": a["total_return"],
            "closed_trades": a["closed_trades"], "win_rate": a["win_rate"], "open_positions": len(p["positions"]),
            "unrealized": p["unrealized"], "price": r.hub.last_px, "errors": r.errors}


@router.get("/meta")
async def meta(request: Request):
    eng = _engine(request)
    runners = list(eng.runners.values())
    sums = [_summary(r, eng) for r in runners]
    total_eq = sum(s["equity"] for s in sums)
    total_init = sum(r.policy.wallet.initial for r in runners)
    return M.clean({
        "mode": eng.mode, "started_ms": eng.started_ms, "now_ms": _now(),
        "portfolio": {"equity": total_eq, "initial": total_init,
                      "total_return": total_eq / total_init - 1 if total_init else 0.0,
                      "open_positions": sum(s["open_positions"] for s in sums),
                      "unrealized": sum(s["unrealized"] for s in sums),
                      "closed_trades": sum(s["closed_trades"] for s in sums)},
        "strategies": sums,
    })


@router.get("/strategies/{sid}/overview")
async def overview(sid: str, request: Request):
    eng = _engine(request)
    r = _runner(eng, sid)
    hub = r.hub
    since = _now() - DAY_MS
    inc = [i for i in eng.store.incidents(since, 200) if i["source"] in (sid, hub.symbol, "engine", "streams")]
    return M.clean({
        "info": r.plugin.info(),
        "market": {"price": hub.last_px, "bid": hub.bid, "ask": hub.ask, "mark": hub.mark,
                   "funding_rate": hub.funding_rate, "next_funding_ms": hub.next_funding_ms,
                   "forming": hub.forming, **{k: v for k, v in hub.health().items()
                                              if k in ("quote_latency_ms", "quote_age_ms", "last_trade_age_ms")}},
        "policy": r.policy.describe(),
        "trend_forecast": r.trend.state if r.trend is not None else None,
        "position": _position(r),
        "account": _account(r, eng),
        "pipeline": {**hub.health(), "evals": r.evals, "last_eval_ms": r.last_eval_ms,
                     "last_eval_duration_ms": r.last_eval_duration_ms, "errors": r.errors,
                     "last_error": r.last_error, "next_close_ms": _next_close(r)},
        "decisions": eng.store.decisions(sid, 60),
        "orders": eng.store.orders(sid, 150),
        "trades": eng.store.trades(sid, 150),
        "health": {"incidents_24h": len(inc), "errors": sum(1 for i in inc if i["level"] == "ERROR"),
                   "warnings": sum(1 for i in inc if i["level"] == "WARNING"), "recent": inc[:20]},
        "now_ms": _now(),
    })


@router.get("/strategies/{sid}/candles")
async def candles(sid: str, request: Request, tf: str = Query("1m"), limit: int = Query(300, ge=10, le=1500)):
    eng = _engine(request)
    r = _runner(eng, sid)
    if tf not in TF_MIN:
        raise HTTPException(400, f"tf must be one of {list(TF_MIN)}")
    m = TF_MIN[tf]
    cs = r.hub.series.candles(m, limit)
    f = r.hub.forming
    if f and not f["closed"]:          # extend with the live forming minute
        P = m * MIN_MS
        start = f["t"] // P * P
        if cs and cs[-1]["time"] == start:
            c = cs[-1]
            c["high"], c["low"], c["close"] = max(c["high"], f["h"]), min(c["low"], f["l"]), f["c"]
            c["volume"] += f["v"]
        elif not cs or start > cs[-1]["time"]:
            cs.append({"time": start, "open": f["o"], "high": f["h"], "low": f["l"], "close": f["c"], "volume": f["v"]})
    since = cs[0]["time"] if cs else 0
    fills = [o for o in eng.store.filled_orders_since(sid, since)]
    markers = sorted(({"time": o["updated_ms"] // (m * MIN_MS) * (m * MIN_MS), "side": o["side"],
                       "intent": o["intent"], "price": o["fill_price"], "qty": o["qty"], "sleeve": o["sleeve"]}
                      for o in fills), key=lambda x: x["time"])
    return M.clean({"tf": tf, "candles": cs, "markers": markers, "positions": r.policy.positions(),
                    "working": r.policy.working_orders()})


@router.get("/statistics")
async def statistics(request: Request):
    eng = _engine(request)
    out = []
    for r in eng.runners.values():
        sid = r.plugin.id
        trades = eng.store.trades(sid)
        curve = eng.store.equity_curve(sid, every_ms=5 * MIN_MS)
        st = M.trade_stats(trades)
        es = M.equity_stats(eng.store.equity_curve(sid), r.policy.wallet.initial)
        out.append({
            "info": r.plugin.info(), "account": _account(r, eng), "stats": st, "equity_stats": es,
            "curve": [{"t": p["ts_ms"], "equity": p["equity"]} for p in curve],
            "monthly": M.monthly_pnl(trades), "sleeves": M.by_sleeve(trades), "exit_reasons": M.exit_reasons(trades),
            "sleeve_signals": r.policy.describe(),
        })
    return M.clean({"now_ms": _now(), "started_ms": eng.started_ms, "strategies": out})


@router.get("/health")
async def health(request: Request):
    eng = request.app.state.engine
    if eng is None:
        return {"ready": False}
    since = _now() - DAY_MS
    return M.clean({"ready": eng.ready, "mode": eng.mode, "hubs": {s: h.health() for s, h in eng.hubs.items()},
                    "incident_counts": eng.store.incident_counts(since), "incidents": eng.store.incidents(since, 50)})


@router.websocket("/ws/{sid}")
async def live_ticks(ws: WebSocket, sid: str):
    """Pushes every new aggTrade print (ts, price, qty) plus top of book ~5x per second, for the live chart."""
    await ws.accept()
    eng = ws.app.state.engine
    if eng is None or not eng.ready or sid not in eng.runners:
        await ws.close(code=1013)
        return
    hub = eng.runners[sid].hub
    last_seq = hub.tick_seq
    last_send = 0.0
    try:
        while True:
            await asyncio.sleep(0.2)
            new = []
            for item in reversed(hub.ticks):
                if item[0] <= last_seq:
                    break
                new.append(item)
            new.reverse()
            now = time.monotonic()
            if not new and now - last_send < 2.0:
                continue
            if new:
                last_seq = new[-1][0]
            await ws.send_json({"ticks": [[t[1], t[2], t[3]] for t in new[-1000:]], "bid": hub.bid, "ask": hub.ask,
                                "last": hub.last_px, "ts": _now()})
            last_send = now
    except (WebSocketDisconnect, RuntimeError):
        pass


@router.get("/analytics")
async def analytics(request: Request, strategy: str = Query("all"), symbol: str = Query("all"),
                    period: str = Query("day")):
    from backend.app.core import analytics as A
    eng = _engine(request)
    if strategy != "all" and strategy not in eng.runners:
        raise HTTPException(404, f"unknown strategy {strategy}")
    if period not in A.PERIODS:
        raise HTTPException(400, f"period must be one of {list(A.PERIODS)}")
    return A.build(eng, strategy, symbol, period, _now())
