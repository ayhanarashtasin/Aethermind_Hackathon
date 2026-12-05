import { useEffect, useState } from 'react'
import { usePoll, type Dict } from './api'
import { utc } from './format'
import Overview from './pages/Overview'
import Statistics from './pages/Statistics'

type Page = 'overview' | 'statistics'

const pageFromHash = (): Page => (window.location.hash.startsWith('#/statistics') ? 'statistics' : 'overview')

function Icon({ name }: { name: Page }) {
  return name === 'overview' ? (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
      <rect x="1.75" y="1.75" width="5.5" height="5.5" rx="1.25" />
      <rect x="8.75" y="1.75" width="5.5" height="5.5" rx="1.25" />
      <rect x="1.75" y="8.75" width="5.5" height="5.5" rx="1.25" />
      <rect x="8.75" y="8.75" width="5.5" height="5.5" rx="1.25" />
    </svg>
  ) : (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
      <path d="M2 13.5h12" strokeLinecap="round" />
      <path d="M4 11V7.5M8 11V3.5M12 11V6" strokeLinecap="round" />
    </svg>
  )
}

export default function App() {
  const [page, setPage] = useState<Page>(pageFromHash)
  const { data: meta, error } = usePoll<Dict>('/api/meta', 3000)

  useEffect(() => {
    const on = () => setPage(pageFromHash())
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])

  const go = (p: Page) => {
    window.location.hash = p === 'overview' ? '#/overview' : '#/statistics'
    setPage(p)
  }

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
              <path d="M2 11.5 6 7.5l3 3 5-6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <div>
            <div className="brand-name">Strategy Bot</div>
            <div className="brand-sub">Binance USD-M · TradFi perps</div>
          </div>
        </div>
        {(['overview', 'statistics'] as Page[]).map((p) => (
          <button key={p} className={`nav-item ${page === p ? 'active' : ''}`} onClick={() => go(p)}>
            <Icon name={p} />
            {p === 'overview' ? 'Overview' : 'Statistics'}
          </button>
        ))}
        <div className="sidebar-foot">
          <div style={{ marginBottom: 8 }}>
            <span className="mode-pill">● {meta?.mode ?? '…'} MODE</span>
          </div>
          Simulated fills on live public market data. No orders reach the exchange.
          <div style={{ marginTop: 8 }}>Started {meta ? utc(meta.started_ms, false) : '—'}</div>
          {error && <div className="err">API: {error}</div>}
        </div>
      </aside>
      <main className="main">
        {!meta ? (
          <div className="loading">{error ? 'Waiting for the engine to warm up…' : 'Loading…'}</div>
        ) : page === 'overview' ? (
          <Overview meta={meta} />
        ) : (
          <Statistics />
        )}
      </main>
    </div>
  )
}
