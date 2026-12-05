import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  LineStyle,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { getJSON, type Dict } from '../api'
import { px as fmtPx } from '../format'

const TFS = ['1m', '5m', '15m', '1h', '4h']
const TF_MS: Record<string, number> = { '1m': 60_000, '5m': 300_000, '15m': 900_000, '1h': 3_600_000, '4h': 14_400_000 }

type Bar = { time: UTCTimestamp; open: number; high: number; low: number; close: number }
const UP = '#10b981'
const DOWN = '#ef4444'

export default function CandleChart({ strategyId, symbol, defaultTf, onLivePrice }: { strategyId: string; symbol: string; defaultTf: string; onLivePrice?: (px: number) => void }) {
  const [tf, setTf] = useState(defaultTf)
  const [legend, setLegend] = useState<Dict | null>(null)
  const [showFills, setShowFills] = useState(true)
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const candles = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const volume = useRef<ISeriesApi<'Histogram'> | null>(null)
  const markers = useRef<ISeriesMarkersPluginApi<Time> | null>(null)
  const lines = useRef<IPriceLine[]>([])
  const fitted = useRef(false)
  const lastPayload = useRef<Dict | null>(null)
  const cur = useRef<Bar | null>(null) // live (last) candle, updated tick by tick
  const curVol = useRef(0)
  const tfRef = useRef(tf)
  tfRef.current = tf
  const [live, setLive] = useState<Bar | null>(null)
  const [streamUp, setStreamUp] = useState(false)
  const priceCb = useRef(onLivePrice)
  priceCb.current = onLivePrice

  // create once
  useEffect(() => {
    if (!box.current) return
    const c = createChart(box.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: '#0b1019' }, textColor: '#8a94a6', fontSize: 11,
        fontFamily: "'JetBrains Mono', Consolas, monospace", attributionLogo: true },
      grid: { vertLines: { color: '#141b27' }, horzLines: { color: '#141b27' } },
      rightPriceScale: { borderColor: '#1d2636' },
      timeScale: { borderColor: '#1d2636', timeVisible: true, secondsVisible: false, rightOffset: 6 },
      crosshair: { mode: 0 },
    })
    const cs = c.addSeries(CandlestickSeries, {
      upColor: UP, downColor: DOWN, borderUpColor: UP, borderDownColor: DOWN, wickUpColor: UP, wickDownColor: DOWN,
      priceLineColor: '#ef4444', priceLineStyle: LineStyle.Dotted,
    })
    const vs = c.addSeries(HistogramSeries, { priceFormat: { type: 'volume' }, priceScaleId: 'vol', lastValueVisible: false,
      priceLineVisible: false })
    c.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })
    cs.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.22 } })
    chart.current = c
    candles.current = cs
    volume.current = vs
    markers.current = createSeriesMarkers(cs, [])
    c.subscribeCrosshairMove((p) => {
      const d = p.seriesData.get(cs) as Dict | undefined
      setLegend(d && 'open' in d ? d : null)
    })
    return () => {
      c.remove()
      chart.current = null
    }
  }, [])

  // reset view when switching timeframe / strategy
  useEffect(() => {
    fitted.current = false
    cur.current = null
    setLive(null)
  }, [tf, strategyId])
  useEffect(() => setTf(defaultTf), [strategyId, defaultTf])

  useEffect(() => {
    let alive = true
    let timer: number | undefined
    const load = async () => {
      try {
        const d = await getJSON(`/api/strategies/${strategyId}/candles?tf=${tf}&limit=400`)
        if (!alive || !candles.current) return
        lastPayload.current = d
        render(d)
      } catch {
        /* keep last frame */
      } finally {
        if (alive) timer = window.setTimeout(load, 10000)
      }
    }
    load()
    return () => {
      alive = false
      window.clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [strategyId, tf])

  // live tick stream (like TradingView): every trade print updates the last candle immediately
  useEffect(() => {
    let ws: WebSocket | null = null
    let retry: number | undefined
    let closed = false
    const connect = () => {
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${window.location.host}/api/ws/${strategyId}`)
      ws.onopen = () => setStreamUp(true)
      ws.onclose = () => {
        setStreamUp(false)
        if (!closed) retry = window.setTimeout(connect, 2000)
      }
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data)
        const ticks: [number, number, number][] = msg.ticks ?? []
        if (!ticks.length || !candles.current) return
        const P = TF_MS[tfRef.current]
        let c = cur.current
        let changed = false
        for (const [ts, p, q] of ticks) {
          const t = ((Math.floor(ts / P) * P) / 1000) as UTCTimestamp
          if (!c || t < c.time) continue
          if (t === c.time) {
            c = { ...c, high: Math.max(c.high, p), low: Math.min(c.low, p), close: p }
            curVol.current += q
          } else {
            c = { time: t, open: c.close, high: Math.max(c.close, p), low: Math.min(c.close, p), close: p }
            curVol.current = q
          }
          changed = true
        }
        if (!changed || !c) return
        cur.current = c
        candles.current.update(c)
        volume.current?.update({ time: c.time, value: curVol.current, color: c.close >= c.open ? '#10b98140' : '#ef444440' })
        setLive(c)
        priceCb.current?.(c.close)
      }
    }
    connect()
    return () => {
      closed = true
      window.clearTimeout(retry)
      ws?.close()
    }
  }, [strategyId])

  useEffect(() => {
    if (lastPayload.current) render(lastPayload.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showFills])

  function render(d: Dict) {
    const cs = candles.current!
    const data: Bar[] = (d.candles as Dict[]).map((k) => ({ time: (k.time / 1000) as UTCTimestamp, open: k.open, high: k.high,
      low: k.low, close: k.close }))
    const lastBar = data.at(-1)
    const prev = cur.current
    if (lastBar && prev && prev.time === lastBar.time) {
      // ticks can be ahead of the server snapshot: keep the more complete view
      lastBar.high = Math.max(lastBar.high, prev.high)
      lastBar.low = Math.min(lastBar.low, prev.low)
      lastBar.close = prev.close
    }
    if (lastBar && (!prev || lastBar.time >= prev.time)) {
      cur.current = { ...lastBar }
      curVol.current = (d.candles as Dict[]).at(-1)?.volume ?? 0
    }
    cs.setData(data)
    volume.current!.setData((d.candles as Dict[]).map((k) => ({ time: (k.time / 1000) as UTCTimestamp, value: k.volume,
      color: k.close >= k.open ? '#10b98140' : '#ef444440' })))
    const ms: SeriesMarker<Time>[] = showFills
      ? (d.markers as Dict[]).map((m) => {
          const buy = m.side === 'BUY'
          return {
            time: (m.time / 1000) as UTCTimestamp,
            position: buy ? 'belowBar' : 'aboveBar',
            color: buy ? UP : DOWN,
            shape: buy ? 'arrowUp' : 'arrowDown',
            text: `${m.intent === 'ENTRY' ? '' : 'x '}${m.side}`,
          } as SeriesMarker<Time>
        })
      : []
    markers.current!.setMarkers(ms)
    for (const l of lines.current) cs.removePriceLine(l)
    lines.current = []
    for (const p of d.positions as Dict[]) {
      lines.current.push(cs.createPriceLine({ price: p.entry_px, color: '#94a3b8', lineStyle: LineStyle.Dashed, lineWidth: 1,
        title: `entry ${p.sleeve}` }))
      if (p.stop) lines.current.push(cs.createPriceLine({ price: p.stop, color: DOWN, lineStyle: LineStyle.Dashed,
        lineWidth: 1, title: 'SL' }))
      if (p.target) lines.current.push(cs.createPriceLine({ price: p.target, color: UP, lineStyle: LineStyle.Solid,
        lineWidth: 1, title: 'TP' }))
    }
    for (const w of (d.working as Dict[]) ?? []) {
      if (w.limit_px) lines.current.push(cs.createPriceLine({ price: w.limit_px, color: '#f59e0b', lineStyle: LineStyle.Dotted,
        lineWidth: 1, title: `limit ${w.intent ?? ''}` }))
    }
    if (!fitted.current && data.length) {
      chart.current!.timeScale().setVisibleLogicalRange({ from: Math.max(0, data.length - 120), to: data.length + 4 })
      fitted.current = true
    }
  }

  const last = lastPayload.current?.candles?.at?.(-1)
  const lg = legend ?? live ?? last
  const chg = lg ? (lg.close / lg.open - 1) * 100 : null

  return (
    <div className="card">
      <div className="card-head">
        <div className="card-title">
          Candlestick Chart <span className="chip warn">{tf}</span>
        </div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <div className="tf-group" role="tablist" aria-label="Timeframe">
            {TFS.map((t) => (
              <button key={t} className={`tf ${t === tf ? 'active' : ''}`} onClick={() => setTf(t)} aria-pressed={t === tf}>
                {t}
              </button>
            ))}
          </div>
          <button className="tf" onClick={() => (fitted.current = false)} title="Reset view">
            Fit
          </button>
        </div>
        <div className="label" style={{ textTransform: 'none' }}>
          <span className="live-dot" style={streamUp ? undefined : { background: '#ef4444', boxShadow: 'none' }} />
          {streamUp ? 'LIVE TICKS' : 'RECONNECTING'} · public Binance
        </div>
      </div>
      <div className="chart-wrap">
        <div className="chart-legend">
          {symbol}.P · {tf} · Binance USD-M{' '}
          {lg && (
            <>
              O <span className={chg! >= 0 ? 'pos' : 'neg'}>{fmtPx(lg.open)}</span> H{' '}
              <span className={chg! >= 0 ? 'pos' : 'neg'}>{fmtPx(lg.high)}</span> L{' '}
              <span className={chg! >= 0 ? 'pos' : 'neg'}>{fmtPx(lg.low)}</span> C{' '}
              <span className={chg! >= 0 ? 'pos' : 'neg'}>{fmtPx(lg.close)}</span>{' '}
              <span className={chg! >= 0 ? 'pos' : 'neg'}>{chg!.toFixed(2)}%</span>
            </>
          )}
        </div>
        <div ref={box} style={{ position: 'absolute', inset: 0 }} />
      </div>
      <div className="chart-foot">
        <div className="legend-items">
          <span className="pos">▲ buy</span>
          <span className="neg">▼ sell</span>
          <span>— entry</span>
          <span className="neg">--- stop (SL)</span>
          <span className="pos">— take-profit (TP)</span>
          <span style={{ color: '#f59e0b' }}>··· working limit</span>
          <label style={{ display: 'inline-flex', gap: 5, alignItems: 'center', cursor: 'pointer' }}>
            <input type="checkbox" checked={showFills} onChange={(e) => setShowFills(e.target.checked)} /> Paper fills
          </label>
        </div>
        <div>Scroll or pinch to zoom · drag to pan · UTC</div>
      </div>
    </div>
  )
}
