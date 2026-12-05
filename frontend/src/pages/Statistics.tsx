import { AreaSeries, ColorType, createChart, type IChartApi, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { usePoll, type Dict } from '../api'
import { duration, num, pct, tone, usd } from '../format'

type Period = 'day' | 'week' | 'month' | 'year'
const PERIODS: { id: Period; label: string; unit: string }[] = [
  { id: 'day', label: 'Daily', unit: 'Day' },
  { id: 'week', label: 'Weekly', unit: 'Week' },
  { id: 'month', label: 'Monthly', unit: 'Month' },
  { id: 'year', label: 'Yearly', unit: 'Year' },
]
const POS = '#10b981'
const NEG = '#ef4444'
const ddPct = (x: number | null | undefined) => (x ? `-${(Math.abs(x) * 100).toFixed(2)}%` : '0.00%')

/* ------------------------------------------------------------------ filters */
function Filters({ f, strategy, symbol, period, set }: {
  f: Dict; strategy: string; symbol: string; period: Period
  set: (k: 'strategy' | 'symbol' | 'period', v: string) => void
}) {
  const strategies = (f.strategies as Dict[]).filter((s) => symbol === 'all' || s.symbol === symbol)
  return (
    <div className="filters card">
      <label className="field">
        <span className="label">Strategy</span>
        <select value={strategy} onChange={(e) => set('strategy', e.target.value)}>
          <option value="all">All strategies ({strategies.length})</option>
          {strategies.map((s) => <option key={s.id} value={s.id}>{s.name} · {s.symbol}</option>)}
        </select>
      </label>
      <label className="field">
        <span className="label">Ticker</span>
        <select value={symbol} onChange={(e) => set('symbol', e.target.value)}>
          <option value="all">All tickers ({f.symbols.length})</option>
          {(f.symbols as string[]).map((s) => <option key={s} value={s}>{s}.P</option>)}
        </select>
      </label>
      <div className="field">
        <span className="label">P&amp;L period</span>
        <div className="tf-group" role="group" aria-label="P&L period">
          {PERIODS.map((p) => (
            <button key={p.id} className={`tf ${p.id === period ? 'active' : ''}`} onClick={() => set('period', p.id)}
              aria-pressed={p.id === period}>{p.label}</button>
          ))}
        </div>
      </div>
      <div className="filters-note">Realized P&amp;L is booked at each trade's exit (UTC) and is net of fees and funding.</div>
    </div>
  )
}

/* ------------------------------------------------------------------ KPI tiles */
function Tile({ label, value, cls = '', sub }: { label: string; value: string; cls?: string; sub?: string }) {
  return (
    <div className="tile">
      <div className="label">{label}</div>
      <div className={`v mono ${cls}`}>{value}</div>
      {sub && <div className="sub">{sub}</div>}
    </div>
  )
}

function Summary({ s }: { s: Dict }) {
  return (
    <div className="tiles">
      <Tile label="Net P&L (realized)" value={usd(s.net, 2, true)} cls={tone(s.net)} sub={`gross ${usd(s.gross, 2, true)}`} />
      <Tile label="Equity" value={usd(s.equity)} sub={`capital ${usd(s.capital, 0)}`} />
      <Tile label="Total return" value={pct(s.total_return)} cls={tone(s.total_return)} sub={`unrealized ${usd(s.unrealized, 2, true)}`} />
      <Tile label="Fees paid" value={usd(s.fees)} sub={`funding ${usd(s.funding, 2, true)}`} />
      <Tile label="Max drawdown" value={ddPct(s.max_drawdown)} cls="neg" sub={`current ${ddPct(s.current_drawdown)}`} />
      <Tile label="Trades" value={String(s.trades)} sub={`${s.wins}W / ${s.losses}L · ${s.open_positions} open`} />
      <Tile label="Win rate" value={s.win_rate != null ? pct(s.win_rate, 1, false) : '—'} sub={`streaks ${s.max_win_streak}W / ${s.max_loss_streak}L`} />
      <Tile label="Profit factor" value={num(s.profit_factor)} sub={`payoff ${num(s.payoff)}`} />
      <Tile label="Expectancy / trade" value={usd(s.expectancy, 2, true)} cls={tone(s.expectancy)} sub={`${num(s.mean_bp, 1, true)} bp avg`} />
      <Tile label="Sharpe / Sortino" value={`${num(s.sharpe)} / ${num(s.sortino)}`} sub="daily, annualized" />
      <Tile label="Avg win / avg loss" value={`${usd(s.avg_win)} / ${usd(s.avg_loss)}`} sub={`best ${usd(s.best_trade, 2, true)} · worst ${usd(s.worst_trade, 2, true)}`} />
      <Tile label="Green / red days" value={`${s.green_days} / ${s.red_days}`} sub={`best ${usd(s.best_day, 2, true)} · worst ${usd(s.worst_day, 2, true)}`} />
      <Tile label="Long P&L" value={usd(s.long_net, 2, true)} cls={tone(s.long_net)} sub={`${s.long_trades} trades`} />
      <Tile label="Short P&L" value={usd(s.short_net, 2, true)} cls={tone(s.short_net)} sub={`${s.short_trades} trades`} />
      <Tile label="Avg hold" value={s.avg_hold_min != null ? duration(s.avg_hold_min * 60000) : '—'} />
    </div>
  )
}

/* ------------------------------------------------------------------ period bar chart (diverging) */
function PeriodBars({ rows, period }: { rows: Dict[]; period: Period }) {
  const [hover, setHover] = useState<number | null>(null)
  const [W, setWidth] = useState(760)
  const box = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const node = box.current
    if (!node) return
    const updateWidth = () => setWidth(node.clientWidth)
    updateWidth()
    const observer = new ResizeObserver(updateWidth)
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  if (!rows.length) return <div ref={box} className="empty">No closed trades in this selection yet.</div>
  const H = W < 420 ? 210 : 250
  const pad = { l: 62, r: 12, t: 12, b: 28 }
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.net)))
  const iw = W - pad.l - pad.r
  const ih = H - pad.t - pad.b
  const zero = pad.t + ih / 2
  const bw = iw / rows.length
  const y = (v: number) => zero - (v / max) * (ih / 2)
  const ticks = [max, max / 2, 0, -max / 2, -max]
  const labelWidth = period === 'day' ? 44 : 64
  const labels = Math.max(1, Math.min(10, Math.floor(iw / labelWidth)))
  const every = Math.ceil(rows.length / labels)
  const h = hover != null ? rows[hover] : null
  return (
    <div ref={box} style={{ position: 'relative' }}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img" aria-label={`${period} net P&L`}
        onPointerLeave={(event) => { if (event.pointerType !== 'touch') setHover(null) }}>
        {ticks.map((t, i) => (
          <g key={i}>
            <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} stroke={t === 0 ? '#334155' : '#161e2b'} />
            <text x={pad.l - 8} y={y(t) + 3} textAnchor="end" fontSize="10" fill="#6b7688" fontFamily="monospace">
              {usd(t, max < 10 ? 2 : 0, true)}
            </text>
          </g>
        ))}
        {rows.map((r, i) => {
          const x = pad.l + i * bw
          const bh = Math.abs(y(r.net) - zero)
          const w = Math.max(1, Math.min(bw - 2, 28))
          const cx = x + (bw - w) / 2
          return (
            <g key={r.key} onPointerEnter={(event) => { if (event.pointerType !== 'touch') setHover(i) }}
              onClick={() => setHover(i)}>
              <rect x={x} y={pad.t} width={bw} height={ih} fill={hover === i ? '#ffffff0a' : 'transparent'} />
              {r.net !== 0 && (
                <rect x={cx} y={r.net > 0 ? y(r.net) : zero} width={w} height={Math.max(bh, 1)} rx={2}
                  fill={r.net > 0 ? POS : NEG} opacity={hover == null || hover === i ? 1 : 0.55} />
              )}
              {i % every === 0 && (
                <text x={Math.min(x + bw / 2, W - labelWidth / 2)} y={H - 8} textAnchor="middle" fontSize="10"
                  fill="#6b7688" fontFamily="monospace">
                  {period === 'day' ? r.key.slice(5) : r.key}
                </text>
              )}
            </g>
          )
        })}
      </svg>
      {h && (
        <div className="tooltip" style={{ left: `clamp(min(120px, 50%), ${pad.l + (hover! + 0.5) * bw}px, max(50%, 100% - 120px))` }}>
          <div className="mono" style={{ fontWeight: 600 }}>{h.key}</div>
          <div>Net <span className={`mono ${tone(h.net)}`}>{usd(h.net, 2, true)}</span> · return <span className="mono">{pct(h.return_pct)}</span></div>
          <div>Trades <span className="mono">{h.trades}</span> ({h.wins}W / {h.losses}L) · fees <span className="mono">{usd(h.fees)}</span></div>
          <div>Cumulative <span className={`mono ${tone(h.cum_net)}`}>{usd(h.cum_net, 2, true)}</span></div>
        </div>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ equity + drawdown (two charts, one axis each) */
function AreaChart({ points, kind }: { points: Dict[]; kind: 'equity' | 'drawdown' }) {
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const series = useRef<ISeriesApi<'Area'> | null>(null)
  useEffect(() => {
    if (!box.current) return
    const c = createChart(box.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor: '#8a94a6', fontSize: 10,
        fontFamily: "'JetBrains Mono', Consolas, monospace", attributionLogo: false },
      grid: { vertLines: { visible: false }, horzLines: { color: '#161e2b' } },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderColor: '#1d2636', timeVisible: true },
      handleScroll: { vertTouchDrag: false },
      localization: {
        priceFormatter: kind === 'equity' ? (v: number) => `$${v.toFixed(2)}` : (v: number) => `${v.toFixed(2)}%`,
      },
    })
    series.current = c.addSeries(AreaSeries, kind === 'equity'
      ? { lineColor: '#3987e5', topColor: '#3987e540', bottomColor: '#3987e505', lineWidth: 2, priceLineVisible: false }
      : { lineColor: NEG, topColor: '#ef444405', bottomColor: '#ef444440', lineWidth: 2, priceLineVisible: false,
          invertFilledArea: true })
    chart.current = c
    return () => c.remove()
  }, [kind])
  useEffect(() => {
    if (!series.current) return
    const seen = new Set<number>()
    series.current.setData(points
      .map((p) => ({ time: Math.floor(p.t / 1000) as UTCTimestamp, value: kind === 'equity' ? p.equity : p.drawdown * 100 }))
      .filter((p) => (seen.has(p.time) ? false : (seen.add(p.time), true))))
    chart.current?.timeScale().fitContent()
  }, [points, kind])
  return <div ref={box} style={{ height: kind === 'equity' ? 190 : 100 }} />
}

/* ------------------------------------------------------------------ calendar heatmap (day-wise) */
function Calendar({ days }: { days: Dict[] }) {
  const map = new Map(days.map((d) => [d.day, d]))
  const max = Math.max(1e-9, ...days.map((d) => Math.abs(d.net)))
  const today = new Date()
  const end = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate())
  const dow = (new Date(end).getUTCDay() + 6) % 7 // Monday = 0
  const start = end - (dow + 7 * 25) * 86400000
  const weeks: { day: string }[][] = []
  for (let t = start; t <= end; t += 86400000) {
    const w = Math.floor((t - start) / (7 * 86400000))
    ;(weeks[w] ||= []).push({ day: new Date(t).toISOString().slice(0, 10) })
  }
  const color = (v: number | undefined) => {
    if (v == null || v === 0) return '#151c28'
    const a = 0.3 + 0.7 * Math.min(1, Math.abs(v) / max)
    return v > 0 ? `rgba(16,185,129,${a.toFixed(2)})` : `rgba(239,68,68,${a.toFixed(2)})`
  }
  return (
    <div className="calendar">
      <div className="calendar-scroll" role="region" aria-label="Daily profit and loss calendar" tabIndex={0}>
        <div className="cal-days">{['Mon', '', 'Wed', '', 'Fri', '', 'Sun'].map((d, i) => <span key={i}>{d}</span>)}</div>
        <div className="cal-grid">
          {weeks.map((w, i) => (
            <div key={i} className="cal-col">
              {w.map((d) => {
                const v = map.get(d.day)
                return (
                  <div key={d.day} className="cal-cell" style={{ background: color(v?.net) }}
                    title={`${d.day}: ${v ? `${usd(v.net, 2, true)} · ${v.trades} trade(s)` : 'no closed trades'}`} />
                )
              })}
            </div>
          ))}
        </div>
      </div>
      <div className="cal-legend">
        <span>Loss</span>
        {[-1, -0.5, 0, 0.5, 1].map((k) => <span key={k} className="cal-cell" style={{ background: color(k * max) }} />)}
        <span>Profit</span>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ tables */
function PeriodTable({ rows, unit }: { rows: Dict[]; unit: string }) {
  const sorted = [...rows].reverse()
  const tot = rows.reduce((a, r) => ({ trades: a.trades + r.trades, wins: a.wins + r.wins, losses: a.losses + r.losses,
    gross: a.gross + r.gross, fees: a.fees + r.fees, funding: a.funding + r.funding, net: a.net + r.net }),
  { trades: 0, wins: 0, losses: 0, gross: 0, fees: 0, funding: 0, net: 0 })
  return (
    <div className="table-wrap" role="region" aria-label={`${unit} profit and loss table`} tabIndex={0} style={{ maxHeight: 420 }}>
      <table className="grid">
        <thead>
          <tr>
            <th>{unit}</th><th className="num">Trades</th><th className="num">Win / Loss</th><th className="num">Win %</th>
            <th className="num">Gross</th><th className="num">Fees</th><th className="num">Funding</th>
            <th className="num">Net P&amp;L</th><th className="num">Return</th><th className="num">Cumulative</th>
            <th className="num">Best trade</th><th className="num">Worst trade</th>
          </tr>
        </thead>
        <tbody>
          {sorted.length === 0 && <tr><td colSpan={12} className="empty">No closed trades in this selection yet.</td></tr>}
          {sorted.map((r) => (
            <tr key={r.key} className={r.trades ? '' : 'idle'}>
              <td className="mono">{r.key}</td>
              <td className="num mono">{r.trades}</td>
              <td className="num mono"><span className="pos">{r.wins}</span> / <span className="neg">{r.losses}</span></td>
              <td className="num mono">{r.win_rate != null ? pct(r.win_rate, 1, false) : '—'}</td>
              <td className={`num mono ${tone(r.gross)}`}>{r.trades ? usd(r.gross, 2, true) : '—'}</td>
              <td className="num mono dim">{r.trades ? usd(r.fees) : '—'}</td>
              <td className={`num mono ${tone(r.funding)}`}>{r.trades ? usd(r.funding, 2, true) : '—'}</td>
              <td className={`num mono ${tone(r.net)}`} style={{ fontWeight: 700 }}>{r.trades ? usd(r.net, 2, true) : '—'}</td>
              <td className={`num mono ${tone(r.return_pct)}`}>{r.trades ? pct(r.return_pct) : '—'}</td>
              <td className={`num mono ${tone(r.cum_net)}`}>{usd(r.cum_net, 2, true)}</td>
              <td className="num mono pos">{r.best != null ? usd(r.best, 2, true) : '—'}</td>
              <td className="num mono neg">{r.worst != null ? usd(r.worst, 2, true) : '—'}</td>
            </tr>
          ))}
        </tbody>
        {sorted.length > 0 && (
          <tfoot>
            <tr>
              <td>Total</td><td className="num mono">{tot.trades}</td>
              <td className="num mono"><span className="pos">{tot.wins}</span> / <span className="neg">{tot.losses}</span></td>
              <td className="num mono">{tot.trades ? pct(tot.wins / tot.trades, 1, false) : '—'}</td>
              <td className={`num mono ${tone(tot.gross)}`}>{usd(tot.gross, 2, true)}</td>
              <td className="num mono dim">{usd(tot.fees)}</td>
              <td className={`num mono ${tone(tot.funding)}`}>{usd(tot.funding, 2, true)}</td>
              <td className={`num mono ${tone(tot.net)}`}>{usd(tot.net, 2, true)}</td>
              <td colSpan={4} />
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  )
}

function GroupTable({ title, rows, keyLabel, compact = false }: { title: string; rows: Dict[]; keyLabel: string; compact?: boolean }) {
  return (
    <div className="card">
      <div className="card-head"><div className="card-title">{title} <span className="count">{rows.length}</span></div></div>
      <div className="table-wrap" role="region" aria-label={title} tabIndex={0} style={{ maxHeight: 300 }}>
        <table className="grid">
          <thead>
            <tr>
              <th>{keyLabel}</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">PF</th>
              {!compact && <th className="num">Avg bp</th>}{!compact && <th className="num">Fees</th>}<th className="num">Net P&amp;L</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={compact ? 5 : 7} className="empty">No closed trades yet.</td></tr>}
            {rows.map((r) => (
              <tr key={r.key}>
                <td className="mono">{r.key}</td>
                <td className="num mono">{r.trades}</td>
                <td className="num mono">{r.win_rate != null ? pct(r.win_rate, 1, false) : '—'}</td>
                <td className="num mono">{num(r.profit_factor)}</td>
                {!compact && <td className={`num mono ${tone(r.mean_bp)}`}>{num(r.mean_bp, 1, true)}</td>}
                {!compact && <td className="num mono dim">{usd(r.fees)}</td>}
                <td className={`num mono ${tone(r.net)}`} style={{ fontWeight: 700 }}>{usd(r.net, 2, true)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Strategies({ rows, onPick }: { rows: Dict[]; onPick: (id: string) => void }) {
  return (
    <div className="card">
      <div className="card-head">
        <div className="card-title">By strategy <span className="count">{rows.length}</span></div>
        <span className="kpi-small">Click a row to focus on that strategy</span>
      </div>
      <div className="table-wrap" role="region" aria-label="By strategy" tabIndex={0} style={{ maxHeight: 360 }}>
        <table className="grid">
          <thead>
            <tr>
              <th>Strategy</th><th>Ticker</th><th className="num">Capital</th><th className="num">Equity</th>
              <th className="num">Return</th><th className="num">Trades</th><th className="num">Win %</th><th className="num">PF</th>
              <th className="num">Fees</th><th className="num">Net P&amp;L</th><th className="num">Unrealized</th>
              <th className="num">Open</th><th className="num">Max DD</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} onClick={() => onPick(r.id)} style={{ cursor: 'pointer' }}>
                <td><b>{r.name}</b></td>
                <td className="mono dim">{r.symbol}.P</td>
                <td className="num mono">{usd(r.capital, 0)}</td>
                <td className="num mono">{usd(r.equity)}</td>
                <td className={`num mono ${tone(r.return)}`}>{pct(r.return)}</td>
                <td className="num mono">{r.trades}</td>
                <td className="num mono">{r.win_rate != null ? pct(r.win_rate, 1, false) : '—'}</td>
                <td className="num mono">{num(r.profit_factor)}</td>
                <td className="num mono dim">{usd(r.fees)}</td>
                <td className={`num mono ${tone(r.net)}`} style={{ fontWeight: 700 }}>{usd(r.net, 2, true)}</td>
                <td className={`num mono ${tone(r.unrealized)}`}>{usd(r.unrealized, 2, true)}</td>
                <td className="num mono">{r.open_positions}</td>
                <td className="num mono neg">{ddPct(r.max_drawdown)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function HBars({ title, rows }: { title: string; rows: Dict[] }) {
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.net)))
  return (
    <div className="card">
      <div className="card-head"><div className="card-title">{title}</div><span className="kpi-small">by entry time, UTC</span></div>
      <div className="hbars">
        {rows.map((r) => (
          <div key={r.key} className="hbar" title={`${r.key}: ${usd(r.net, 2, true)} · ${r.trades} trade(s)`}>
            <span className="mono dim">{r.key}</span>
            <div className="hbar-neg">{r.net < 0 && <div style={{ width: `${(-r.net / max) * 100}%`, background: NEG }} />}</div>
            <div className="hbar-pos">{r.net > 0 && <div style={{ width: `${(r.net / max) * 100}%`, background: POS }} />}</div>
            <span className={`mono ${tone(r.net)}`} style={{ textAlign: 'right' }}>{r.trades ? usd(r.net, 2, true) : '—'}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

function Details({ d }: { d: Dict }) {
  const info = d.info
  const pol = d.policy
  const R = info.research ?? {}
  const params: [string, string][] = [
    ['Ticker', `${info.symbol}.P`], ['Timeframe', info.timeframe], ['Execution', pol.policy],
    ['Starting capital', usd(info.initial_capital, 0)],
  ]
  if (pol.policy === 'TakerSleeves') {
    params.push(['Sleeves', `${pol.sleeves.length}`], ['Exposure', `${num(pol.fraction, 1)}x total, ${num(pol.max_leverage, 1)}x max`],
      ['Per sleeve', `${pct(pol.sleeve_share, 0, false)} of equity`], ['Cooldown after stop', `${pol.cooldown_bars_after_stop} bars`])
  } else if (pol.policy === 'MakerFirst') {
    params.push(['Leverage', `${pol.leverage}x`], ['Timed exit', `${pol.hold_hours}h`], ['Rules', (pol.sleeves ?? []).join(', ')])
  }
  return (
    <div className="stats-grid">
      <div className="card">
        <div className="card-head"><div className="card-title">Strategy details · {info.name}</div></div>
        <div className="kpi-small" style={{ marginBottom: 12, lineHeight: 1.6 }}>{info.description}</div>
        <div className="params">
          {params.map(([k, v]) => <div key={k}><span className="label">{k}</span><span className="mono">{v}</span></div>)}
        </div>
        {pol.policy === 'TakerSleeves' && (
          <div style={{ marginTop: 12, display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {(pol.sleeves as string[]).map((s) => <span key={s} className="chip mono">{s}</span>)}
          </div>
        )}
      </div>
      <div className="card">
        <div className="card-head">
          <div className="card-title">Research (backtest) record</div>
          {R.run_id && <span className="mono muted" style={{ fontSize: 10.5 }}>{R.run_id}</span>}
        </div>
        {R.oos_trades == null ? (
          <div className="empty">{R.note ?? 'No research record supplied for this strategy.'}</div>
        ) : (
          <div className="params">
            {([
              ['Out-of-sample window', R.oos_window], ['Trades', String(R.oos_trades)], ['Win rate', pct(R.win_rate, 1, false)],
              ['Profit factor', num(R.profit_factor)], ['Mean per trade', `${num(R.mean_bp, 2, true)} bp`],
              ['Net return', pct(R.net_return, 1)], ['Max drawdown', pct(R.max_drawdown, 1, false)],
              ['Sharpe / Sortino', `${num(R.sharpe)} / ${num(R.sortino)}`], ['Backtest capital', usd(R.initial_capital, 0)],
            ] as [string, string][]).map(([k, v]) => <div key={k}><span className="label">{k}</span><span className="mono">{v}</span></div>)}
          </div>
        )}
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ page */
export default function Statistics() {
  const [sel, setSel] = useState(() => {
    const saved = JSON.parse(localStorage.getItem('stats-filters') || '{}')
    return { strategy: saved.strategy ?? 'all', symbol: saved.symbol ?? 'all', period: (saved.period ?? 'day') as Period }
  })
  const set = (k: 'strategy' | 'symbol' | 'period', v: string) => {
    setSel((s) => {
      const n = { ...s, [k]: v } as typeof s
      if (k === 'symbol' && v !== 'all') n.strategy = 'all'
      localStorage.setItem('stats-filters', JSON.stringify(n))
      return n
    })
  }
  const q = `/api/analytics?strategy=${encodeURIComponent(sel.strategy)}&symbol=${encodeURIComponent(sel.symbol)}&period=${sel.period}`
  const { data, error } = usePoll<Dict>(q, 10000)
  const p = useMemo(() => PERIODS.find((x) => x.id === sel.period)!, [sel.period])

  if (!data) return <div className="loading">{error ? `Statistics unavailable: ${error}` : 'Loading statistics…'}</div>
  const s = data.summary
  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">Statistics</h1>
          <div className="page-sub">Profit &amp; loss by day, week, month and year, with breakdowns for every strategy and ticker</div>
        </div>
      </div>
      <Filters f={data.filters} strategy={sel.strategy} symbol={sel.symbol} period={sel.period} set={set} />
      <Summary s={s} />
      <div className="stats-grid">
        <div className="card">
          <div className="card-head">
            <div className="card-title">{p.label} net P&amp;L <span className="count">{data.periods.length}</span></div>
            <span className="kpi-small">green = profit · red = loss · hover or tap a bar</span>
          </div>
          <PeriodBars rows={data.periods} period={sel.period} />
        </div>
        <div className="card">
          <div className="card-head">
            <div className="card-title">Equity &amp; drawdown</div>
            <span className={`mono ${tone(s.total_return)}`}>{pct(s.total_return)}</span>
          </div>
          {data.equity.length ? (
            <>
              <AreaChart points={data.equity} kind="equity" />
              <div className="label" style={{ margin: '8px 0 2px' }}>Drawdown from peak</div>
              <AreaChart points={data.equity} kind="drawdown" />
            </>
          ) : <div className="empty">Equity history starts once the engine has run for a few minutes.</div>}
        </div>
      </div>
      <div className="card">
        <div className="card-head">
          <div className="card-title">{p.label} P&amp;L table</div>
          <span className="kpi-small">Return = period net ÷ equity at the start of the period</span>
        </div>
        <PeriodTable rows={data.periods} unit={p.unit} />
      </div>
      <div className="card">
        <div className="card-head">
          <div className="card-title">Daily P&amp;L calendar</div>
          <span className="kpi-small">last 26 weeks · hover a day</span>
        </div>
        <Calendar days={data.calendar} />
      </div>
      <Strategies rows={data.by_strategy} onPick={(id) => set('strategy', id)} />
      <div className="breakdowns">
        <GroupTable title="By ticker" rows={data.by_symbol} keyLabel="Ticker" compact />
        <GroupTable title="By side" rows={data.by_side} keyLabel="Side" compact />
        <GroupTable title="By exit reason" rows={data.by_exit} keyLabel="Exit" compact />
      </div>
      <GroupTable title="By sleeve / rule" rows={data.by_sleeve} keyLabel="Strategy · sleeve" />
      <div className="stats-grid">
        <HBars title="P&L by hour of day" rows={data.by_hour} />
        <HBars title="P&L by weekday" rows={data.by_weekday} />
      </div>
      {data.details && <Details d={data.details} />}
    </>
  )
}
