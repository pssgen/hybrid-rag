import { useCallback, useEffect, useRef, useState } from "react"

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Any = any

export async function api<T = Any>(path: string, opt: { method?: string; json?: unknown; body?: BodyInit } = {}): Promise<T> {
  let r: Response
  try {
    r = await fetch("/api" + path, {
      method: opt.method ?? (opt.json !== undefined || opt.body ? "POST" : "GET"),
      headers: opt.json !== undefined ? { "content-type": "application/json" } : undefined,
      body: opt.json !== undefined ? JSON.stringify(opt.json) : opt.body,
    })
  } catch {
    throw new Error("The app is not responding. Check that it is still running.")
  }
  const b = await r.json().catch(() => null)
  if (!r.ok) throw new Error(problem(b, r.status))
  return b as T
}

export function problem(b: Any, status: number) {
  if (typeof b?.detail === "string") return b.detail
  if (Array.isArray(b?.detail)) return b.detail.map((d: Any) => String(d.msg).replace(/^Value error, /, "")).join(" ")
  return `Something went wrong (error ${status}).`
}

/** Loads on mount and on reload(). Keeps the last data while reloading. */
export function useLoad<T = Any>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const turn = useRef(0)
  const reload = useCallback(async () => {
    if (!path) return
    const mine = ++turn.current
    try {
      const d = await api<T>(path)
      if (mine === turn.current) { setData(d); setError(null) }
    } catch (e) {
      if (mine === turn.current) setError((e as Error).message)
    }
  }, [path])
  useEffect(() => { void reload() }, [reload, ...deps])
  return { data, error, reload, setData }
}

export async function follow(id: string, step?: (j: Any) => void) {
  for (;;) {
    const j = (await api<Any[]>("/jobs")).find((x) => x.id === id)
    if (!j) return null
    step?.(j)
    if (j.status === "done") return j
    if (j.status === "failed") throw new Error(j.error || "The job failed.")
    await new Promise((r) => setTimeout(r, 900))
  }
}

export const plural = (n: number, w: string) => `${Number(n).toLocaleString()} ${w}${n === 1 ? "" : "s"}`
export const pct = (x: number | null | undefined, d = 0) => (x == null ? "–" : (x * 100).toFixed(d) + "%")
export const ms = (x: number | null | undefined) => (x == null ? "–" : x >= 1000 ? (x / 1000).toFixed(1) + " s" : Math.round(x) + " ms")
export const when = (s: string) => new Date(s).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })
export const collectionName = (c: string) => ({ default: "My documents", sample: "Sample documents" })[c] ?? c

export function useRoute() {
  const read = () => location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent)
  const [r, set] = useState(read)
  useEffect(() => { const f = () => { set(read()); scrollTo(0, 0) }; addEventListener("hashchange", f); return () => removeEventListener("hashchange", f) }, [])
  return r
}
