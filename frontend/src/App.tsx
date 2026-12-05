import { useEffect, useRef, useState } from 'react'
import { usePoll, type Dict } from './api'
import { utc } from './format'
import Overview from './pages/Overview'
import Statistics from './pages/Statistics'

type Page = 'overview' | 'statistics'

const pageFromHash = (): Page => (window.location.hash.startsWith('#/statistics') ? 'statistics' : 'overview')
const pages: { id: Page; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'statistics', label: 'Statistics' },
]

function Icon({ name }: { name: Page | 'menu' | 'close' }) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5"
      strokeLinecap="round" aria-hidden="true">
      {name === 'overview' && (
        <>
          <rect x="1.75" y="1.75" width="5.5" height="5.5" rx="1.25" />
          <rect x="8.75" y="1.75" width="5.5" height="5.5" rx="1.25" />
          <rect x="1.75" y="8.75" width="5.5" height="5.5" rx="1.25" />
          <rect x="8.75" y="8.75" width="5.5" height="5.5" rx="1.25" />
        </>
      )}
      {name === 'statistics' && <path d="M2 13.5h12M4 11V7.5M8 11V3.5M12 11V6" />}
      {name === 'menu' && <path d="M2.5 4h11M2.5 8h11M2.5 12h11" />}
      {name === 'close' && <path d="m4 4 8 8M12 4l-8 8" />}
    </svg>
  )
}

function SidebarContent({ page, meta, error, onClose }: {
  page: Page; meta: Dict | null; error: string | null; onClose?: () => void
}) {
  return (
    <div className="sidebar-content">
      <div className="brand">
        <div className="brand-mark">
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
            <path d="M2 11.5 6 7.5l3 3 5-6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </div>
        <div>
          <div className="brand-name">Strategy Bot</div>
          <div className="brand-sub">Binance USD-M · TradFi perps</div>
        </div>
        {onClose && (
          <button type="button" className="sidebar-toggle drawer-close" aria-label="Close sidebar" onClick={onClose}>
            <Icon name="close" />
          </button>
        )}
      </div>
      <nav className="sidebar-nav" aria-label="Dashboard">
        {pages.map(({ id, label }) => (
          <a key={id} href={`#/${id}`} className={`nav-item ${page === id ? 'active' : ''}`}
            aria-current={page === id ? 'page' : undefined} onClick={onClose}>
            <Icon name={id} />
            {label}
          </a>
        ))}
      </nav>
      <div className="sidebar-foot">
        <div style={{ marginBottom: 8 }}>
          <span className="mode-pill">● {meta?.mode ?? '…'} MODE</span>
        </div>
        Simulated fills on live public market data. No orders reach the exchange.
        <div style={{ marginTop: 8 }}>Started {meta ? utc(meta.started_ms, false) : '—'}</div>
        {error && <div className="err">API: {error}</div>}
      </div>
    </div>
  )
}

export default function App() {
  const [page, setPage] = useState<Page>(pageFromHash)
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const drawer = useRef<HTMLDialogElement>(null)
  const { data: meta, error } = usePoll<Dict>('/api/meta', 3000)

  useEffect(() => {
    const on = () => {
      setPage(pageFromHash())
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])

  useEffect(() => {
    const compact = window.matchMedia('(max-width: 800px)')
    const onResize = (event: MediaQueryListEvent) => {
      if (!event.matches) drawer.current?.close()
    }
    compact.addEventListener('change', onResize)
    return () => compact.removeEventListener('change', onResize)
  }, [])

  const closeDrawer = () => drawer.current?.close()
  const sidebarLabel = sidebarOpen ? 'Close sidebar' : 'Open sidebar'

  return (
    <div className={`shell${sidebarOpen ? '' : ' sidebar-collapsed'}`}>
      <aside className="sidebar" id="desktop-sidebar" hidden={!sidebarOpen}>
        <SidebarContent page={page} meta={meta} error={error} />
      </aside>
      <dialog ref={drawer} className="sidebar-drawer" id="mobile-sidebar" aria-label="Dashboard navigation"
        onClose={(event) => setDrawerOpen(event.currentTarget.open)}
        onClick={(event) => {
          if (event.target === event.currentTarget) closeDrawer()
        }}>
        <SidebarContent page={page} meta={meta} error={error} onClose={closeDrawer} />
      </dialog>
      <main className="main">
        <header className="sidebar-toolbar">
          <button type="button" className="sidebar-toggle desktop-toggle" aria-label={sidebarLabel} title={sidebarLabel}
            aria-controls="desktop-sidebar" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen((open) => !open)}>
            <Icon name={sidebarOpen ? 'close' : 'menu'} />
          </button>
          <button type="button" className="sidebar-toggle mobile-toggle" aria-label="Open sidebar"
            aria-haspopup="dialog" aria-controls="mobile-sidebar" aria-expanded={drawerOpen}
            onClick={(event) => {
              event.currentTarget.focus()
              drawer.current?.showModal()
              setDrawerOpen(true)
            }}>
            <Icon name="menu" />
          </button>
          <span className="brand-name mobile-brand">Strategy Bot</span>
        </header>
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
