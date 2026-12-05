# Multi-Strategy Trading Bot: Plan

## 1. Goal

Run several independent strategies on Binance USD-M TradFi perpetuals from one process, with a dark dashboard that has two pages:

- **Overview:** a per-strategy live view modeled on the reference screenshots.
- **Statistics:** live results compared across strategies and against the research results.

Strategies at launch:

| ID | Symbol | Source | Research status | Execution policy |
|---|---|---|---|---|
| `aapl_lux_eq_omni` | AAPLUSDT | `research_notes/aapl_lux_eq_omni_strategy.md` | **REJECTED** (failed DSR, PBO, max-month-share) | `TakerSleeves` |
| `aapl_lux_eq_mr` | AAPLUSDT | `research_notes/aapl_lux_eq_mr_strategy.md` | **RESEARCH_ONLY** | `TakerSleeves` |
| `googl_lux_eq_v3` | GOOGLUSDT | `research_notes/googl_lux_eq_v3_strategy.md` | **RESEARCH_ONLY** | `TakerSleeves` |
| `xau_im8w` | XAUUSDT | IM8/WKS rules plus the paper execution spec | written rules (no research parity claimed) | `MakerFirst` |

**Mode: PAPER only in this pass.** The engine uses real public Binance market data (klines, book ticker, aggTrades, premium index, open interest, funding) and simulates the fills. Live order routing is a defined interface with no implementation (see section 7). None of the three lab strategies passed the research gates, so the dashboard shows each one's research status.

## 2. Architecture: shared core, a plug-in for each strategy

```
backend/app/
  core/                      SHARED by every strategy
    bars.py                  lab-compatible Bars (contiguous 1m grid, gap flag, feature cache)
    features.py              verbatim port of lab.features (epoch-aligned HTF; no "fixes")
    auxdata.py               live open interest and premium series using lab.data.aux causal rules
    signals.py               lab Signals contract (subset)
    nyclock.py               zoneinfo NY clock (checked against the hard-coded 2026 DST code)
    market/                  Binance REST and WebSocket clients; one MarketHub per symbol
    execution/
      contract.py            tick, step and min-notional rounding from exchangeInfo
      wallet.py              virtual wallet per strategy (cash, fees, funding, realized PnL)
      policies/taker_sleeves.py   per-sleeve slots, taker entries and exits (lab engine semantics)
      policies/maker_first.py     XAU single slot, maker attempt then market fallback
    store.py                 SQLite WAL ledger: orders, fills, trades, decisions, equity, incidents, state
    metrics.py               win rate, PF, drawdown, Sharpe, monthly P&L, per-sleeve stats
    plugin.py                StrategyPlugin base class and registry
    engine.py                wires hubs, plugins and policies; lifecycle; restart recovery
  strategies/                ONE FOLDER PER STRATEGY
    eq_lux/lib.py            shared LuxAlgo equity library (verbatim port of eq_lux_lib)
    eq_lux/aapl_lux_eq_omni.py, aapl_lux_eq_mr.py, googl_lux_eq_v3.py
    xau_im8w/strategy.py     verbatim compute_signals; plugin definition
  api/routes.py              FastAPI read-only JSON API
frontend/                    React, Vite, TypeScript and lightweight-charts; built output served by FastAPI
config/app.yaml              enabled strategies, capital, sleeves, fees
```

**Adding a strategy** takes one new folder under `strategies/` that subclasses `StrategyPlugin` and picks a policy (an existing one or a new one), plus one entry in `config/app.yaml`. Market data, the ledger, wallets, metrics, the API and the dashboard all pick it up automatically.

**Shared market data.** Both AAPL strategies read the same AAPLUSDT hub, so there is one WebSocket stream and one set of bars per symbol.

## 3. Strategy and execution semantics

### `TakerSleeves` (the three lab strategies)

This policy mirrors `lab/engine/fast.py`, `exact.py`, `riskctl.py` and `runner/pipeline.py`:

- **Sleeves.** Each selected sleeve has its own position slot, one position at a time; signals that arrive while the slot is busy are skipped.
- **Sizing.** Notional is `equity × fraction / len(selected_sleeves)`, capped so total exposure stays at or below `max_leverage × equity`. Quantity is floored to the lot step, and an entry below min notional is skipped.
- **Decisions.** A decision is taken on each closed 1m bar. A market entry is placed 150 ms after the bar close and fills at the live ask (long) or bid (short), plus 0.5 bp slippage and the 5 bp taker fee.
- **Stops.** Stop and target are set from the entry fill and rounded to the tick. The stop triggers on an aggTrade print at or through it and fills with 2 bp stop slippage.
- **Targets.** `target_taker`: a touch triggers a market fill with 0.5 bp slippage and the taker fee.
- **Time exit.** At the open of `entry_bar + max_hold` minutes.
- **Signal exit.** `exit_long` closes the position at the next bar after the signal bar's close, plus 150 ms.
- **Cooldown.** For `omni` and `v3`, a same-direction cooldown of 60 bars after a stop, kept per sleeve.
- **Funding.** Booked at each settlement while a position is open: `-side × qty × mark × rate`.
- **Live sleeve selection** comes from each run's latest walk-forward fold and can be overridden in config:
  - `aapl_lux_eq_omni`: fold 8 `[0,3,2,4,5,9,7,14,10,12,15,13]`, `fraction 3.0`, `max_leverage 3.5`
  - `aapl_lux_eq_mr`: fold 7 `[0,8,4]`, `fraction 1.5`, `max_leverage 2.5`
  - `googl_lux_eq_v3`: the last fold (8) selected **no** sleeves. The default uses fold 7 `[13,6,1,8]` (`fraction 2.2`, `max_leverage 3.0`), and the dashboard shows a warning.
- **History.** At boot, 30 days of 1m klines are loaded. Each decision is evaluated on a rolling 30-day window; an 11-day window would be too short for the 1h EMA200 and the 240-bar NATR quantile. `tests/test_research_parity.py::*_window` shows that the 30-day window reproduces sampled research entries 60/60 for every strategy.
- **Aux data.** The premium index (1m klines, polled each minute) feeds omni sleeve 14. Open interest (5m `openInterestHist`, polled) feeds GOOGL sleeve 13.

### `MakerFirst` (XAU IM8W, exactly as specified)

- **Signals.** 5m bars are built from 1m klines, with gaps forward-filled because `compute_signals` requires contiguous bars. The IM8 and WKS rules are copied verbatim.
- **Slot.** One position or working entry at a time; a signal that arrives while the slot is busy is skipped.
- **Entry submission.** No earlier than the signal close + 150 ms or the decision-available time + 150 ms. A decision that becomes available 60 s or more after the signal close is skipped.
- **Maker attempt.** Buy at the bid or sell at the ask, with the price fixed for 5 minutes. It fills only if a later aggTrade prints at least 1 tick through the limit.
- **Market fallback.** At the deadline, fill at the fresh ask (buys) or bid (sells), plus 1 bp. If no quote is available, use the print's aggressor side.
- **Exit.** Becomes eligible at the signal close + 8 h + 150 ms and follows the same maker-then-market path.
- **Quantity.** Calculated at the fill as `floor(2·wallet / (fill·(1+2·fee)) / 0.001)·0.001`.
- **Wallet and costs.** The wallet starts at 1,000 USDT. Maker fee is 2 bp and taker fee 5 bp. Funding settles in (entry fill, exit fill].

## 4. Research integrity

- **Sealed holdout.** The window 2026-10-28 to 2026-12-04 stays sealed. No trades are ever simulated over it. Warmup bars may cover it, since they only feed indicators. Paper trading starts at process start.
- **Parity test.** The ported signal code runs on pre-2026-10-27 historical 1m data (`BacktestPipeline/lab_cache`). Its entry decision times are compared with the research `trades.csv`.
- **NY clock test.** The `zoneinfo` NY clock is tested to give output identical to the hard-coded 2026 DST code throughout 2026.

## 5. Dashboard (dark, modeled on the reference screenshots)

**Sidebar: Overview and Statistics.**

**Overview.** The top of the page has a portfolio strip (total equity, P&L, open positions across strategies) and one tab per strategy. Each strategy tab shows:

1. **KPI cards:**
   - live price, with quote latency
   - strategy card: status, active sleeves, next decision
   - active position and P&L
   - market data pipeline: bars and aux freshness
2. **Account strip:** equity, wallet, total return, wins and losses, PF, max drawdown, fees, closed trades.
3. **Candlestick chart:** timeframe switch (1m, 5m, 15m, 1h, 4h), fill markers and a live price line.
4. **Strategy Decisions feed:** a card for each executed or skipped decision.
5. **Order Execution and Audit Log:** a table of every order.
6. **Trade Journal:** round trips with net P&L and hold time.
7. **System Health bar:** incidents, errors and warnings.

**Statistics.** A comparison table across strategies, equity curves, monthly P&L, a per-sleeve breakdown, and research OOS metrics next to live paper metrics. The research status badges stay visible.

## 6. Build order

1. Core: bars, features, nyclock, signals, contract, wallet and store, with unit tests.
2. Market hub: REST warmup, WebSocket streams, aux pollers, gap backfill.
3. Lab strategy plugins and the `TakerSleeves` policy, plus the parity test against research `trades.csv`.
4. XAU plugin and the `MakerFirst` policy, with unit tests on the fill rules.
5. Engine wiring, restart recovery and the FastAPI API.
6. React dashboard: Overview, then Statistics.
7. End-to-end run against live Binance, then screenshots of both pages.

## 7. Known risks and decisions for later

- **Netting in live trading.** The two AAPL strategies would net against each other on one Binance one-way account. Live routing needs hedge mode or one sub-account per strategy. `LiveExecutor` is an interface only.
- **Fee tier.** Fees are assumed at VIP0 and have not been verified against the account.
- **GOOGL sleeve selection.** The last research fold selected nothing; the fold-7 default is a judgment call.
- **Market hours.** The TradFi perps trade 24/7, but weekend liquidity is thin, so expect few signals on weekends.
