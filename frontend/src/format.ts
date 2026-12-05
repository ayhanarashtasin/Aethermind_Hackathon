export const isNum = (x: unknown): x is number => typeof x === 'number' && Number.isFinite(x)

export function usd(x: number | null | undefined, digits = 2, signed = false): string {
  if (!isNum(x)) return '—'
  const s = Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  const sign = x < 0 ? '-' : signed && x > 0 ? '+' : ''
  return `${sign}$${s}`
}

export function num(x: number | null | undefined, digits = 2, signed = false): string {
  if (!isNum(x)) return '—'
  const s = x.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  return signed && x > 0 ? `+${s}` : s
}

export function pct(x: number | null | undefined, digits = 2, signed = true): string {
  if (!isNum(x)) return '—'
  const v = x * 100
  return `${signed && v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

export const tone = (x: number | null | undefined) => (!isNum(x) || x === 0 ? '' : x > 0 ? 'pos' : 'neg')

const pad = (n: number) => String(n).padStart(2, '0')

export function utc(ms: number | null | undefined, withSec = true): string {
  if (!isNum(ms)) return '—'
  const d = new Date(ms)
  const s = `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(
    d.getUTCMinutes(),
  )}`
  return withSec ? `${s}:${pad(d.getUTCSeconds())} UTC` : `${s} UTC`
}

export function shortDate(ms: number): string {
  const d = new Date(ms)
  const mon = d.toLocaleString('en-US', { month: 'short', timeZone: 'UTC' })
  return `${mon} ${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`
}

export function duration(ms: number | null | undefined): string {
  if (!isNum(ms) || ms < 0) return '—'
  const m = Math.floor(ms / 60000)
  const h = Math.floor(m / 60)
  const d = Math.floor(h / 24)
  if (d > 0) return `${d}d ${h % 24}h`
  if (h > 0) return `${h}h ${m % 60}m`
  if (m > 0) return `${m}m`
  return `${Math.floor(ms / 1000)}s`
}

export function countdown(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return h > 0 ? `${h}h ${pad(m)}m` : `${m}m ${pad(s % 60)}s`
}

/** Price with sensible precision for the symbol scale. */
export function px(x: number | null | undefined): string {
  if (!isNum(x)) return '—'
  return num(x, x >= 1000 ? 2 : x >= 1 ? 2 : 6)
}

export function qty(x: number | null | undefined): string {
  if (!isNum(x)) return '—'
  return x.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })
}

export const STATUS_LABEL: Record<string, string> = {
  REJECTED: 'Research: REJECTED',
  RESEARCH_ONLY: 'Research only',
  WRITTEN_RULES: 'Written rules',
}

/** Categorical series slots (dark-mode steps of the validated reference palette), assigned by strategy order. */
export const SERIES = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#0ca30c', '#9085e9', '#e66767']
