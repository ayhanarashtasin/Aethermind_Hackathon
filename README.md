# Strategy Bot: multi-strategy paper trading on Binance USD-M TradFi perps

This bot runs several independent strategies in one process: AAPLUSDT.P, GOOGLUSDT.P and XAUUSDT.P today, with more to come. A dark dashboard has two pages, **Overview** and **Statistics**. The design is in [PLAN.md](PLAN.md).

> **Mode: PAPER.** The bot reads real public Binance market data (klines, book ticker, aggTrades, mark price, funding, premium index, open interest) and simulates every fill. **No orders reach the exchange.** None of the three lab strategies passed their research gates: `aapl_lux_eq_omni` is REJECTED, and `aapl_lux_eq_mr` and `googl_lux_eq_v3` are RESEARCH_ONLY. The status badges were removed from the dashboard at the user's request; the research metrics and failed gates still appear on the Statistics page.

## Run

```powershell
# one-time setup
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
cd frontend; npm install; npm run build; cd ..

# start the engine and the dashboard
.venv\Scripts\python.exe -m backend.app.main          # http://127.0.0.1:8000
# or double-click start.bat
```

For frontend development, run `cd frontend; npm run dev`. Vite starts on port 5173 and proxies `/api` to port 8000.

At startup the bot loads 30 days of 1m history per symbol (10 days for XAU). That history only warms up the indicators; **trading starts at process start**, and no trades are ever simulated over history. State is persisted in `data/ledger.sqlite3`, a SQLite WAL ledger, and restored on restart.

## Strategies

| ID | Symbol | Policy | Live sleeves | Sizing |
|---|---|---|---|---|
| `aapl_lux_eq_omni` | AAPLUSDT | TakerSleeves | fold 8: `[0,3,2,4,5,9,7,14,10,12,15,13]` | 3.0× split across sleeves, 3.5× max |
| `aapl_lux_eq_mr` | AAPLUSDT | TakerSleeves | fold 7: `[0,8,4]` | 1.5×, 2.5× max |
| `googl_lux_eq_v3` | GOOGLUSDT | TakerSleeves | fold 7: `[13,6,1,8]` (fold 8 selected none) | 2.2×, 3.0× max |
| `xau_im8w` | XAUUSDT | MakerFirst | IM8 and WKS rules | 2× wallet, 1,000 USDT |

Sleeve selections, sizing and capital are set in `config/app.yaml`.

### XAUUSDT 12-hour trend forecast

On **Overview → XAU IM8W**, the forecast shows the model signal and both class probabilities for the next 12 hours. The bot refreshes it five minutes after each UTC hour closes. The Random Forest, HistGradientBoosting and LightGBM ensemble uses the notebook's causal features and 55% signal threshold. Paper orders still follow the IM8/WKS rules.

By default, the bot fits the ensemble on the latest 28 days of Binance public market data at startup and refits every 14 days while running. That training window differs from the notebook's research period, so its reported research scores do not apply to the live forecast. To fit on the original dataset, install `requirements-dev.txt` for Parquet support and set `trend_forecast.training_data` under `xau_im8w` in `config/app.yaml` to the path of the notebook's `XAUUSDT_USDM_DATA` directory. That model is fitted at startup and uses live inputs for each hourly forecast. Set `trend_forecast.enabled` to `false` to disable it.

## Architecture

```
backend/app/core/        shared by every strategy
  bars, features,       lab-compatible 1m bars; lab.features ported verbatim;
  auxdata               causal open interest and premium (named auxdata: "aux" is reserved on Windows)
  market/hub.py          one hub per symbol: REST warmup, multiplexed WebSocket streams, gap repair, aux polling
  execution/policies/    TakerSleeves (lab engine semantics) and MakerFirst (XAU spec)
  store.py, metrics.py   SQLite ledger and statistics
  plugin.py, engine.py   strategy plug-in contract, registry and runtime
backend/app/strategies/  one folder per strategy (signal code copied verbatim from the research notes)
backend/app/api/         read-only JSON API used by the dashboard
frontend/                React, Vite, TypeScript and lightweight-charts
```

### Adding a strategy

1. Create `backend/app/strategies/<name>/strategy.py` with a `StrategyPlugin` subclass decorated with `@register("<kind>")`.
2. Implement `evaluate(bars) -> decision` and `make_policy()`, either reusing `TakerSleevesPolicy` or `MakerFirstPolicy` or writing a new `ExecutionPolicy`.
3. Import the module in `backend/app/strategies/__init__.py`.
4. Add `- kind: <kind>` to `config/app.yaml`.

The market data, ledger, wallet, API and both dashboard pages pick the new strategy up automatically.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```

- **`tests/test_core.py`:**
  - the NY clock matches the research 2026 DST rule for every minute of 2026;
  - bars gap-fill correctly;
  - TakerSleeves sizing, stops, targets, time and signal exits, and cooldown behave as specified;
  - MakerFirst fills on trade-through only (a touch does not fill), falls back to market, skips late decisions, applies funding, and exits on time.
- **`tests/test_research_parity.py`:** runs the live signal code on the research 1m data, which stops before 2026-10-27 so the sealed holdout stays closed. It reproduces **100%** of research OOS entries: omni 583/583, mr 217/217, v3 332/332. It is skipped if `E:\EC\BacktestPipeline` is absent.

## Not done yet

- **Live order routing is not implemented.** `aapl_lux_eq_omni` and `aapl_lux_eq_mr` trade the same symbol, so on one one-way Binance account their positions would net against each other. Live trading needs hedge mode or one sub-account per strategy.
- **Fees are assumed, not verified.** They use the VIP0 tier (5 bp taker, 2 bp maker).
- **XAU has no research parity claim.** The `im8w_exact_1000` reference module is absent.
