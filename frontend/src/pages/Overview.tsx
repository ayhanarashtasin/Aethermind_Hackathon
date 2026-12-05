import { useEffect, useState } from 'react'
import { usePoll, type Dict } from '../api'
import CandleChart from '../components/CandleChart'
import { countdown, duration, num, pct, px, qty, shortDate, tone, usd, utc } from '../format'

function useNow(every = 1000) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), every)
    return () => window.clearInterval(t)
  }, [every])
  return now
}

function StrategyTabs({ meta, active, onPick }: { meta: Dict; active: string; onPick: (id: string) => void }) {
  return (
    <div className="tabs" role="tablist" aria-label="Strategies">
      {meta.strategies.map((s: Dict) => (
        <button key={s.id} role="tab" aria-selected={s.id === active} className={`tab ${s.id === active ? 'active' : ''}`}
          onClick={() => onPick(s.id)}>
          <div className="tab-top">
            <span className="tab-name">{s.name}</span>
          </div>
          <div className="tab-meta">
            <span className="mono">{s.symbol}.P</span>
            <span className={`mono ${tone(s.total_return)}`}>{pct(s.total_return)}</span>
            <span>{s.open_positions} open</span>
            <span>{s.closed_trades} closed</span>
          </div>
        </button>
      ))}
    </div>
  )
}

function Kpis({ d, now, livePx }: { d: Dict; now: number; livePx: number | null }) {
  const m = d.market
  const pos = d.position
  const a = d.account
  const pl = d.pipeline
  const pol = d.policy
  const info = d.info
  const lat = m.quote_latency_ms
  const healthy = pl.ws?.public === 'connected' && pl.ws?.market === 'connected' && (m.quote_age_ms ?? 1e9) < 15000
  const next = pl.next_close_ms - now
  const lastSig = pol.last_signal
  return (
    <div className="kpis">
      <div className="card kpi">
        <div className="label">Live Binance USD-M price</div>
        <div className="kpi-row">
          <div className="kpi-big">${px(livePx ?? m.price)}</div>
          <span className="chip mono">{lat != null ? `${Math.abs(lat)} ms` : '—'}</span>
        </div>
        <div className="kpi-row kpi-small">
          <span>
            Bid <span className="mono">{px(m.bid)}</span> · Ask <span className="mono">{px(m.ask)}</span>
          </span>
          <span className={healthy ? 'pos' : 'neg'} style={{ fontWeight: 600, fontSize: 11 }}>
            {healthy ? 'HEALTHY' : 'DEGRADED'}
          </span>
        </div>
      </div>

      <div className="card kpi">
        <div className="kpi-row">
          <div className="label">
            {info.timeframe} · {pol.policy === 'MakerFirst' ? 'IM8 / WKS rules' : `${pol.sleeves?.length ?? 0} sleeves`}
          </div>
          <span className="chip warn">{info.timeframe.toUpperCase()}</span>
        </div>
        <div className="kpi-row">
          <span className="signal-box">
            {pol.policy === 'MakerFirst'
              ? `MAKER-FIRST · ${pol.leverage}x`
              : `TAKER SLEEVES · ${num(pol.fraction, 1)}x / ${num(pol.max_leverage, 1)} max`}
          </span>
          <span className="kpi-small mono">
            {pol.policy === 'MakerFirst' ? `${pol.hold_hours}h timed exit` : `${pct(pol.sleeve_share, 0, false)} per sleeve`}
          </span>
        </div>
        <div className="kpi-row kpi-small">
          <span>Next decision: <span className="mono">{countdown(next)}</span></span>
          <span className="pos" style={{ fontWeight: 600, fontSize: 11 }}>
            {pol.policy === 'MakerFirst'
              ? pol.phase === 'FLAT'
                ? lastSig?.tag
                  ? `LAST ${lastSig.tag}: ${lastSig.side > 0 ? 'LONG' : lastSig.side < 0 ? 'SHORT' : 'NO TRADE'}`
                  : 'WAITING FOR 08:00 NY / SUN 18:05'
                : pol.phase.replace('_', ' ')
              : pol.open_sleeves > 0
                ? `${pol.open_sleeves} SLEEVE(S) IN POSITION`
                : 'SCANNING EVERY 1M CLOSE'}
          </span>
        </div>
      </div>

      <div className="card kpi">
        <div className="label">Active position &amp; P&amp;L</div>
        <div className="kpi-row">
          <div className="kpi-mid">
            {qty(pos.net_qty)} <span className="dim" style={{ fontSize: 13 }}>{info.symbol.replace('USDT', '')}</span>
          </div>
          <span className={`chip ${tone(a.realized_net)}`}>Realized PnL: {usd(a.realized_net, 2, true)}</span>
        </div>
        <div className="kpi-row kpi-small">
          <span>Avg entry: <span className="mono">{pos.avg_entry ? px(pos.avg_entry) : '—'}</span></span>
          <span className="mono">{pos.side}</span>
        </div>
        <div className="kpi-row kpi-small">
          <span>
            Unrealized: <span className={`mono ${tone(pos.unrealized)}`}>{usd(pos.unrealized, 2, true)}</span>
          </span>
          <span>Notional: <span className="mono">{usd(pos.notional)}</span></span>
        </div>
      </div>

      <div className="card kpi">
        <div className="label">Market data pipeline</div>
        <div className="kpi-row">
          <div className="kpi-mid">{num(pl.messages, 0)}</div>
          <span className="chip">Eval: {pl.last_eval_duration_ms != null ? `${Math.round(pl.last_eval_duration_ms)} ms` : '—'}</span>
        </div>
        <div className="kpi-row kpi-small">
          <span>1m bars: <span className="mono">{num(pl.bars, 0)}</span></span>
          <span>Evals: <span className="mono">{num(pl.evals, 0)}</span></span>
        </div>
        <div className="kpi-row kpi-small">
          <span>
            {pl.needs_premium ? `Premium age ${duration(pl.premium_age_ms)}` : pl.needs_oi ? `OI age ${duration(pl.oi_age_ms)}` : 'No aux feeds'}
          </span>
          <span>Reconnects: <span className="mono">{pl.reconnects}</span></span>
        </div>
      </div>
    </div>
  )
}

function Account({ a }: { a: Dict }) {
  return (
    <div className="card account">
      <div className="stat big">
        <div className="label">Total equity (paper)</div>
        <div className="v">{usd(a.equity)}</div>
      </div>
      <div className="stat">
        <div className="label">Wallet balance</div>
        <div className="v">{usd(a.wallet)}</div>
      </div>
      <div className="stat">
        <div className="label">Total return</div>
        <div className={`v ${tone(a.total_return)}`}>{pct(a.total_return)}</div>
      </div>
      <div className="stat">
        <div className="label">Win / Loss</div>
        <div className="v">
          <span className="pos">{a.wins}W</span> / <span className="neg">{a.losses}L</span>
        </div>
      </div>
      <div className="stat">
        <div className="label">Profit factor</div>
        <div className="v">{num(a.profit_factor)}</div>
      </div>
      <div className="stat">
        <div className="label">Max drawdown</div>
        <div className="v neg">{a.max_drawdown ? `-${(a.max_drawdown * 100).toFixed(2)}%` : '0.00%'}</div>
      </div>
      <div className="stat">
        <div className="label">Fees paid</div>
        <div className="v">{usd(a.fees)}</div>
      </div>
      <div className="stat">
        <div className="label">Funding</div>
        <div className={`v ${tone(a.funding)}`}>{usd(a.funding, 2, true)}</div>
      </div>
      <div className="right">
        TRADES: <span className="mono" style={{ color: 'var(--text)' }}>{a.closed_trades}</span> closed · start{' '}
        <span className="mono">{usd(a.initial, 0)}</span>
      </div>
    </div>
  )
}

type TrendForecast = {
  status: 'warming_up' | 'ready' | 'stale' | 'unavailable'
  forecast: {
    signal: 'UPTREND' | 'DOWNTREND' | 'NEUTRAL'
    p_up: number
    p_down_or_flat: number
    anchor_close_price: number
    anchor_close_ms: number
    horizon_end_ms: number
  } | null
}

function GoldTrend({ trend }: { trend: TrendForecast }) {
  const forecast = trend.forecast
  const labels = { UPTREND: 'Uptrend', DOWNTREND: 'Downtrend', NEUTRAL: 'Neutral' }
  return (
    <section className="card" aria-label="XAUUSDT 12-hour trend forecast">
      <div className="card-head">
        <div className="card-title">XAUUSDT 12-hour trend forecast</div>
        {trend.status === 'stale' && <span className="chip warn">Last available forecast</span>}
      </div>
      {forecast ? (
        <div className="account">
          <div className="stat">
            <div className="label">Model signal</div>
            <div className={`v ${forecast.signal === 'UPTREND' ? 'pos' : forecast.signal === 'DOWNTREND' ? 'neg' : ''}`}>
              {labels[forecast.signal]}
            </div>
          </div>
          <div className="stat">
            <div className="label">Up probability</div>
            <div className="v">{pct(forecast.p_up, 1, false)}</div>
          </div>
          <div className="stat">
            <div className="label">Down or flat probability</div>
            <div className="v">{pct(forecast.p_down_or_flat, 1, false)}</div>
          </div>
          <div className="stat">
            <div className="label">Reference close (USDT)</div>
            <div className="v">{num(forecast.anchor_close_price)}</div>
          </div>
          <div className="stat">
            <div className="label">Hourly candle close</div>
            <div className="v">{utc(forecast.anchor_close_ms, false)}</div>
          </div>
          <div className="stat">
            <div className="label">Forecast through</div>
            <div className="v">{utc(forecast.horizon_end_ms, false)}</div>
          </div>
        </div>
      ) : (
        <div className="dim">
          {trend.status === 'warming_up' ? 'Loading market history and fitting the model.' : 'Forecast unavailable. The bot will retry.'}
        </div>
      )}
    </section>
  )
}

function kindChip(kind: string) {
  if (kind === 'ENTER_LONG') return <span className="chip blue">BUY / ENTER LONG</span>
  if (kind === 'ENTER_SHORT') return <span className="chip violet">SELL / ENTER SHORT</span>
  if (kind === 'EXIT') return <span className="chip blue">CLOSE / EXIT</span>
  return <span className="chip">{kind}</span>
}

function Decisions({ decisions, now, nextClose }: { decisions: Dict[]; now: number; nextClose: number }) {
  return (
    <div className="card" style={{ display: 'flex', flexDirection: 'column' }}>
      <div className="card-head">
        <div className="card-title">
          Strategy Decisions <span className="count">{decisions.length}</span>
        </div>
        <span className="kpi-small">
          Next close: <span className="mono" style={{ color: 'var(--accent)' }}>{countdown(nextClose - now)}</span>
        </span>
      </div>
      <div className="feed">
        {decisions.length === 0 && (
          <div className="empty">
            No decisions yet.
            <br />
            The engine evaluates every closed bar; entries appear here as they fire.
          </div>
        )}
        {decisions.map((d) => (
          <div className="feed-item" key={d.decision_id}>
            <div className="kpi-row">
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {kindChip(d.kind)}
                <span className={`chip ${d.status === 'EXECUTED' ? 'pos' : d.status === 'WORKING' ? 'warn' : ''}`}>{d.status}</span>
              </div>
              <span className="mono muted" style={{ fontSize: 11 }}>{utc(d.ts_ms)}</span>
            </div>
            <div className="row">
              <span className="k">Sleeve</span>
              <span className="mono">{d.sleeve ?? '—'}</span>
            </div>
            <div className="row">
              <span className="k">{d.status === 'EXECUTED' ? 'Execution price' : 'Price'}</span>
              <span className="mono">{d.price != null ? `$${px(d.price)}` : '—'}</span>
            </div>
            {d.qty != null && (
              <div className="row">
                <span className="k">Quantity</span>
                <span className="mono">{qty(d.qty)}</span>
              </div>
            )}
            {d.detail && <div className="detail">{d.detail}</div>}
          </div>
        ))}
      </div>
    </div>
  )
}

function Orders({ orders, base }: { orders: Dict[]; base: string }) {
  return (
    <div className="card">
      <div className="card-head">
        <div className="card-title">
          Order Execution &amp; Audit Log <span className="label" style={{ textTransform: 'none' }}>SQLite WAL ledger</span>
        </div>
        <span className="kpi-small">Every order event is persisted idempotently by client order ID</span>
      </div>
      <div className="table-wrap" role="region" aria-label="Order execution and audit log" tabIndex={0}>
        <table className="grid">
          <thead>
            <tr>
              <th>Time (UTC)</th><th>Client Order ID</th><th>Sleeve</th><th>Side</th><th>Type</th>
              <th className="num">Qty ({base})</th><th className="num">Target Price</th><th className="num">Fill Price</th>
              <th className="num">Fee (USDT)</th><th>Status</th><th>Reason</th>
            </tr>
          </thead>
          <tbody>
            {orders.length === 0 && (
              <tr><td colSpan={11} className="empty">No orders yet.</td></tr>
            )}
            {orders.map((o) => (
              <tr key={o.client_order_id}>
                <td className="mono muted">{utc(o.updated_ms)}</td>
                <td className="mono">{o.client_order_id}</td>
                <td className="mono dim">{o.sleeve ?? '—'}</td>
                <td className={o.side === 'BUY' ? 'side-buy' : 'side-sell'}>{o.side}</td>
                <td className="dim">{o.order_type}{o.liquidity ? ` · ${o.liquidity}` : ''}</td>
                <td className="num mono" style={{ fontWeight: 700 }}>{qty(o.qty)}</td>
                <td className="num mono dim">{o.target_price != null ? `$${px(o.target_price)}` : '—'}</td>
                <td className="num mono" style={{ fontWeight: 700 }}>{o.fill_price != null ? `$${px(o.fill_price)}` : '—'}</td>
                <td className="num mono dim">{o.fee != null ? usd(o.fee, 4) : '—'}</td>
                <td>
                  <span className={`chip ${o.status === 'FILLED' ? 'pos' : o.status === 'WORKING' ? 'warn' : o.status === 'SKIPPED' ? '' : 'neg'}`}>
                    {o.status}
                  </span>
                </td>
                <td className="dim">{o.reason ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Journal({ trades }: { trades: Dict[] }) {
  return (
    <div className="card">
      <div className="card-head">
        <div className="card-title">
          Trade Journal <span className="count">{trades.length} round-trips</span>
        </div>
      </div>
      <div className="table-wrap" role="region" aria-label="Trade journal" tabIndex={0}>
        <table className="grid">
          <thead>
            <tr>
              <th>#</th><th>Entry</th><th>Exit</th><th>Sleeve</th><th>Side</th><th className="num">Qty</th>
              <th className="num">Entry $</th><th className="num">Exit $</th><th className="num">Fees</th>
              <th className="num">Net P&amp;L</th><th className="num">Net bp</th><th>Exit</th><th>Hold time</th>
            </tr>
          </thead>
          <tbody>
            {trades.length === 0 && (
              <tr><td colSpan={13} className="empty">No closed round-trips yet.</td></tr>
            )}
            {trades.map((t, i) => (
              <tr key={t.trade_id}>
                <td className="muted">{trades.length - i}</td>
                <td className="mono">{shortDate(t.entry_ms)}</td>
                <td className="mono">{shortDate(t.exit_ms)}</td>
                <td className="mono dim">{t.sleeve}</td>
                <td className={t.side === 'LONG' ? 'side-long' : 'side-short'}>{t.side}</td>
                <td className="num mono">{qty(t.qty)}</td>
                <td className="num mono">{px(t.entry_px)}</td>
                <td className="num mono">{px(t.exit_px)}</td>
                <td className="num mono dim">{usd(t.fees)}</td>
                <td className={`num mono ${tone(t.net)}`} style={{ fontWeight: 700 }}>
                  {t.net > 0 ? '✓ ' : '✕ '}{usd(t.net, 2, true)}
                </td>
                <td className={`num mono ${tone(t.net_bp)}`}>{num(t.net_bp, 1, true)}</td>
                <td className="dim">{t.exit_reason}</td>
                <td className="muted">{duration(t.exit_ms - t.entry_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function OpenPositions({ pos }: { pos: Dict }) {
  if (!pos.positions.length && !pos.working.length) return null
  return (
    <div className="card">
      <div className="card-head">
        <div className="card-title">
          Open Positions <span className="count">{pos.positions.length}</span>
          {pos.working.length > 0 && <span className="chip warn">{pos.working.length} working</span>}
        </div>
      </div>
      <div className="table-wrap" role="region" aria-label="Open positions" tabIndex={0}>
        <table className="grid">
          <thead>
            <tr>
              <th>Sleeve</th><th>Side</th><th className="num">Qty</th><th className="num">Entry</th><th className="num">Stop</th>
              <th className="num">Target</th><th>Opened</th><th>Time exit</th><th className="num">Funding</th>
              <th className="num">Unrealized</th>
            </tr>
          </thead>
          <tbody>
            {pos.positions.map((p: Dict) => (
              <tr key={p.sleeve}>
                <td className="mono">{p.sleeve}</td>
                <td className={p.side > 0 ? 'side-long' : 'side-short'}>{p.side > 0 ? 'LONG' : 'SHORT'}</td>
                <td className="num mono">{qty(p.qty)}</td>
                <td className="num mono">{px(p.entry_px)}</td>
                <td className="num mono neg">{px(p.stop)}</td>
                <td className="num mono pos">{p.target ? px(p.target) : 'time exit'}</td>
                <td className="mono dim">{utc(p.entry_ms, false)}</td>
                <td className="mono dim">{utc(p.expires_ms, false)}{p.exiting ? ` · exiting (${p.exiting})` : ''}</td>
                <td className={`num mono ${tone(p.funding)}`}>{usd(p.funding, 2, true)}</td>
                <td className={`num mono ${tone(p.unrealized)}`}>{usd(p.unrealized, 2, true)}</td>
              </tr>
            ))}
            {pos.working.map((w: Dict, i: number) => (
              <tr key={`w${i}`}>
                <td className="mono">{w.sleeve}</td>
                <td className={w.side > 0 ? 'side-buy' : 'side-sell'}>{w.side > 0 ? 'BUY' : 'SELL'} ({w.intent ?? 'ENTRY'})</td>
                <td className="num mono">—</td>
                <td className="num mono">{w.limit_px ? px(w.limit_px) : 'awaiting quote'}</td>
                <td colSpan={2} className="dim">{w.type} working</td>
                <td colSpan={4} className="mono dim">deadline {utc(w.due_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export default function Overview({ meta }: { meta: Dict }) {
  const ids: string[] = meta.strategies.map((s: Dict) => s.id)
  const [active, setActive] = useState<string>(() => {
    const saved = localStorage.getItem('strategy')
    return saved && ids.includes(saved) ? saved : ids[0]
  })
  const [livePx, setLivePx] = useState<number | null>(null)
  const pick = (id: string) => {
    setActive(id)
    setLivePx(null)
    localStorage.setItem('strategy', id)
  }
  const { data: d, error } = usePoll<Dict>(`/api/strategies/${active}/overview`, 2000)
  const now = useNow()
  const p = meta.portfolio

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">Overview</h1>
          <div className="page-sub">Live paper trading across every enabled strategy</div>
        </div>
        <div className="portfolio">
          <div className="stat">
            <div className="label">Portfolio equity</div>
            <div className="v">{usd(p.equity)}</div>
          </div>
          <div className="stat">
            <div className="label">Return</div>
            <div className={`v ${tone(p.total_return)}`}>{pct(p.total_return)}</div>
          </div>
          <div className="stat">
            <div className="label">Unrealized</div>
            <div className={`v ${tone(p.unrealized)}`}>{usd(p.unrealized, 2, true)}</div>
          </div>
          <div className="stat">
            <div className="label">Open / Closed</div>
            <div className="v">{p.open_positions} / {p.closed_trades}</div>
          </div>
        </div>
      </div>

      <StrategyTabs meta={meta} active={active} onPick={pick} />

      {error && !d && <div className="err">Could not load {active}: {error}</div>}
      {!d ? (
        <div className="loading">Loading {active}…</div>
      ) : (
        <>
          {d.info.warnings?.length > 0 && (
            <div className="warning-bar">
              <span>⚠</span>
              <div>{d.info.warnings.map((w: string) => <div key={w}>{w}</div>)}</div>
            </div>
          )}
          <Kpis d={d} now={now} livePx={livePx} />
          <Account a={d.account} />
          {d.trend_forecast && <GoldTrend trend={d.trend_forecast} />}
          <div className="split">
            <CandleChart strategyId={active} symbol={d.info.symbol} defaultTf={d.info.timeframe === '5m' ? '5m' : '15m'}
              onLivePrice={setLivePx} />
            <Decisions decisions={d.decisions} now={now} nextClose={d.pipeline.next_close_ms} />
          </div>
          <OpenPositions pos={d.position} />
          <Orders orders={d.orders} base={d.info.symbol.replace('USDT', '')} />
          <Journal trades={d.trades} />
          <div className="card health">
            <span className="dim">🛡 System Health · {d.info.symbol} feed {d.pipeline.ws.market}/{d.pipeline.ws.public}</span>
            <div className="items">
              <span>Incidents (24h): <span className="mono" style={{ color: 'var(--text)' }}>{d.health.incidents_24h}</span></span>
              <span>Errors: <span className="mono neg">{d.health.errors}</span></span>
              <span>Warnings: <span className="mono" style={{ color: 'var(--warn)' }}>{d.health.warnings}</span></span>
              {d.pipeline.last_error && <span className="neg">Last error: {d.pipeline.last_error}</span>}
            </div>
          </div>
        </>
      )}
    </>
  )
}
