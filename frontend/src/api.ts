import { useEffect, useRef, useState } from 'react'

export type Dict = Record<string, any>

export async function getJSON<T = Dict>(path: string): Promise<T> {
  const r = await fetch(path)
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
  return r.json()
}

/** Poll an endpoint; keeps the last good payload while a refresh is in flight or fails. */
export function usePoll<T = Dict>(path: string | null, everyMs: number) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const pathRef = useRef(path)
  pathRef.current = path

  useEffect(() => {
    if (!path) return
    let alive = true
    let timer: number | undefined
    setData(null)
    const tick = async () => {
      try {
        const d = await getJSON<T>(path)
        if (alive && pathRef.current === path) {
          setData(d)
          setError(null)
        }
      } catch (e) {
        if (alive) setError(String(e))
      } finally {
        if (alive) timer = window.setTimeout(tick, everyMs)
      }
    }
    tick()
    return () => {
      alive = false
      window.clearTimeout(timer)
    }
  }, [path, everyMs])

  return { data, error }
}
