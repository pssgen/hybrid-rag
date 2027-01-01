import { ArrowLeftIcon, DownloadIcon, FileIcon, Trash2Icon, UploadIcon } from "lucide-react"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { toast } from "sonner"
import { loadSamples } from "@/App"
import { Act, Confirm, Loading, Page, Pick, Problem } from "@/components/common"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Item, ItemActions, ItemContent, ItemDescription, ItemGroup, ItemMedia, ItemTitle } from "@/components/ui/item"
import { Progress } from "@/components/ui/progress"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, collectionName, plural, useLoad, type Any } from "@/lib/api"
import { added } from "@/views/ask"

/** Uploads and index work that is running or has failed. */
export function useJobs(onChange: () => void) {
  const [jobs, setJobs] = useState<Any[]>([])
  const active = useRef(-1), wake = useRef<() => void>(() => {}), cb = useRef(onChange)
  cb.current = onChange
  const poll = useCallback(async () => {
    try {
      const js = (await api<Any[]>("/jobs")).filter((j) => ["ingest", "reindex"].includes(j.kind) && j.status !== "done")
      const n = js.filter((j) => j.status !== "failed").length
      setJobs(js)
      if (n !== active.current) { if (active.current >= 0) cb.current(); active.current = n }
    } catch { /* the page's own request reports an unreachable app */ }
    wake.current()
  }, [])
  useEffect(() => {
    let stop = false
    void (async () => { while (!stop) { await poll(); await new Promise<void>((r) => { const t = setTimeout(r, active.current > 0 ? 1000 : 6000); wake.current = () => { if (active.current > 0) { clearTimeout(t); setTimeout(r, 1000) } } }) } })()
    return () => { stop = true }
  }, [poll])
  return { jobs, poll }
}

export function JobList({ jobs, poll, compact }: { jobs: Any[]; poll: () => void; compact?: boolean }) {
  const busy = jobs.filter((j) => j.status !== "failed"), bad = jobs.filter((j) => j.status === "failed")
  if (!jobs.length) return null
  return (
    <div className={`space-y-3 ${compact ? "pb-3" : ""}`}>
      {busy.length > 0 && <div role="status"><div className="mb-1.5 flex justify-between gap-3 text-sm"><span className="truncate">{busy.length === 1 ? `Preparing ${busy[0].label}` : `Preparing ${busy.length} documents`}</span><span className="shrink-0 text-muted-foreground">{busy.length === 1 ? busy[0].stage : ""}</span></div><Progress value={(busy.reduce((a, j) => a + (j.progress || 0), 0) / busy.length) * 100} aria-label="Progress" /></div>}
      {bad.slice(0, compact ? 2 : 10).map((j) => (
        <Alert key={j.id} variant="destructive"><AlertDescription className="flex flex-wrap items-center gap-2"><span className="min-w-0 flex-1 break-words"><strong>{j.label}</strong>: {j.error}</span>
          <span className="flex gap-1"><Act size="sm" variant="outline" run={async () => { await api(`/jobs/${j.id}/retry`, { json: {} }); poll() }}>Try again</Act><Act size="sm" variant="ghost" run={async () => { await api(`/jobs/${j.id}`, { method: "DELETE" }); poll() }}>Dismiss</Act></span></AlertDescription></Alert>
      ))}
    </div>
  )
}

export function useUpload(done: () => void, collection = "default") {
  const ref = useRef<HTMLInputElement>(null)
  const send = useCallback(async (files: File[]) => {
    if (!files.length) return
    const f = new FormData()
    files.forEach((x) => f.append("files", x))
    f.append("collection", collection)
    try { added(await api<Any[]>("/documents", { body: f })) } catch (e) { toast.error((e as Error).message) }
    done()
  }, [done, collection])
  return { send, pick: () => ref.current?.click(), input: <input ref={ref} type="file" multiple hidden onChange={(e) => { void send([...(e.target.files ?? [])]); e.target.value = "" }} /> }
}

export function UploadArea({ onChange, samples }: { onChange: () => void; samples?: boolean }) {
  const { send, pick, input } = useUpload(onChange)
  const [over, setOver] = useState(false)
  return (
    <div onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); void send([...e.dataTransfer.files]) }}
      className={`flex flex-col items-start gap-3 rounded-xl border border-dashed p-5 sm:flex-row sm:items-center ${over ? "border-ring bg-muted" : ""}`}>
      {input}
      <Button onClick={pick}><UploadIcon />Upload files</Button>
      <p className="flex-1 text-sm text-muted-foreground">Or drop them here. PDF, Word, Excel, PowerPoint, images, web pages, data and code.</p>
      {samples && <Act variant="ghost" run={async () => { await loadSamples(); onChange() }}>Try with samples</Act>}
    </div>
  )
}

export function Documents() {
  const docs = useLoad<Any[]>("/documents")
  const jobs = useJobs(docs.reload)
  const [q, setQ] = useState("")
  const [all, setAll] = useState(false)
  const found = (docs.data ?? []).filter((d) => `${d.title} ${d.filename}`.toLowerCase().includes(q.toLowerCase()))
  const groups = [...new Set(found.map((d) => d.collection as string))].sort((a, b) => Number(a === "sample") - Number(b === "sample"))
  const facts = (d: Any) => [d.type?.toUpperCase(), d.pages > 1 && plural(d.pages, "page"), d.tables > 0 && plural(d.tables, "table"), d.images > 0 && plural(d.images, "image")].filter(Boolean).join(", ")
  return (
    <Page title="Documents" actions={(docs.data?.length ?? 0) > 8 && <Input type="search" placeholder="Find by name" aria-label="Find by name" value={q} onChange={(e) => setQ(e.target.value)} className="w-52" />}>
      <div className="space-y-6">
        <UploadArea onChange={jobs.poll} samples={!docs.data?.some((d) => d.collection === "sample")} />
        <JobList {...jobs} />
        {docs.error ? <Problem text={docs.error} retry={docs.reload} /> : !docs.data ? <Loading /> : !docs.data.length ? <p className="text-sm text-muted-foreground">No documents yet.</p> : !found.length ? <p className="text-sm text-muted-foreground">No document matches “{q}”.</p> : groups.map((g) => {
          const ds = found.filter((d) => d.collection === g), cut = !all && !q && ds.length > 30 ? ds.slice(0, 30) : ds
          return (
            <section key={g}>
              {groups.length > 1 && <h2 className="mb-2 text-sm font-medium">{collectionName(g)}</h2>}
              <ItemGroup className="gap-0 divide-y rounded-xl border">
                {cut.map((d) => (
                  <Item key={d.id} role="listitem" className="rounded-none border-0">
                    <ItemMedia><FileIcon className="size-4 text-muted-foreground" /></ItemMedia>
                    <ItemContent className="min-w-0"><ItemTitle className="max-w-full"><a href={`#documents/${d.id}`} className="truncate underline-offset-4 hover:underline">{d.title}</a></ItemTitle>
                      <ItemDescription className="line-clamp-none">{facts(d)}{d.chunks === 0 && ". Not searchable yet"}{d.warnings?.length > 0 && <span className="mt-0.5 block text-amber-700 dark:text-amber-400">{d.warnings[0]}{d.warnings.length > 1 && ` And ${d.warnings.length - 1} more.`}</span>}</ItemDescription></ItemContent>
                    <ItemActions><Confirm size="icon-sm" aria-label={`Delete ${d.title}`} title={`Delete ${d.title}?`} text="This removes the file, its search index and every stored trace that contains its text. It cannot be undone." action="Delete" run={async () => { await api(`/documents/${d.id}`, { method: "DELETE" }); toast.success(`${d.title} deleted.`); await docs.reload() }}><Trash2Icon /></Confirm></ItemActions>
                  </Item>
                ))}
              </ItemGroup>
              {cut.length < ds.length && <Button variant="ghost" className="mt-2" onClick={() => setAll(true)}>Show all {ds.length}</Button>}
            </section>
          )
        })}
      </div>
    </Page>
  )
}

export function DocumentDetail({ id }: { id: string }) {
  const { data: d, error, reload } = useLoad(`/documents/${id}`)
  const list = useLoad<Any[]>("/documents")
  const [kind, setKind] = useState("all"), [page, setPage] = useState("")
  const how = list.data?.find((x) => x.id === id)?.chunking
  const blocks = useMemo(() => (d?.blocks ?? []).filter((b: Any) => (kind === "all" || b.kind === kind) && (!page || (b.page <= +page && (b.page_end || b.page) >= +page))), [d, kind, page])
  const back = <Button variant="ghost" size="sm" nativeButton={false} render={<a href="#documents" />}><ArrowLeftIcon />Documents</Button>
  if (error) return <Page title="Document" actions={back}><Problem text={error} retry={reload} /></Page>
  if (!d) return <Page title="Document" actions={back}><Loading rows={5} /></Page>
  const n = (k: string) => d.blocks.filter((b: Any) => b.kind === k).length
  const kinds: [string, string][] = [["all", "Everything"], ...(n("table") ? [["table", `Tables (${n("table")})`] as [string, string]] : []), ...(n("image") ? [["image", `Images (${n("image")})`] as [string, string]] : [])]
  let last: number | undefined
  return (
    <Page title={d.title} text={how && `Split for search by ${how.strategy.replace("_", "-")}, because ${how.reason}.`} actions={<>{back}{d.has_file && <Button variant="outline" size="sm" nativeButton={false} render={<a href={`/api/documents/${id}/file`} />}><DownloadIcon />Original</Button>}</>}>
      {d.warnings?.map((w: string) => <Alert key={w} className="mb-4"><AlertDescription>{w}</AlertDescription></Alert>)}
      {(kinds.length > 1 || d.pages.length > 1) && <div className="mb-4 flex flex-wrap gap-2">{kinds.length > 1 && <Pick label="Show" value={kind} onChange={setKind} items={kinds} />}{d.pages.length > 1 && <Pick label="Page" value={page} onChange={setPage} items={[["", "All pages"], ...d.pages.map((p: Any): [string, string] => [String(p.number), p.label || `Page ${p.number}`])]} />}</div>}
      <div className="space-y-3 text-sm leading-relaxed">
        {blocks.slice(0, 800).map((b: Any) => {
          const mark = b.page && b.page !== last && d.pages.length > 1
          last = b.page
          return (
            <div key={b.i} className="break-words">
              {mark && <p className="pt-3 pb-1 text-xs text-muted-foreground">Page {b.page}</p>}
              {b.kind === "heading" ? <p className={`font-semibold ${b.level === 1 ? "pt-2 text-base" : ""}`}>{b.text}</p> : b.kind === "code" ? <pre className="overflow-x-auto rounded-lg bg-muted p-3 text-xs">{b.text}</pre>
                : b.image ? <figure><img src={`/api/images/${b.image}`} alt={b.text.slice(0, 200)} loading="lazy" className="max-w-full rounded-lg border bg-white" /><figcaption className="mt-1 whitespace-pre-wrap text-xs text-muted-foreground">{b.text}</figcaption></figure>
                : b.table ? <Grid t={b.table} pages={b.page_end > b.page ? `pages ${b.page} to ${b.page_end}` : ""} /> : <p className="whitespace-pre-wrap">{b.text}</p>}
            </div>
          )
        })}
        {blocks.length > 800 && <p className="text-muted-foreground">Showing the first 800 of {blocks.length} blocks. Choose a page to see the rest.</p>}
      </div>
    </Page>
  )
}

const Grid = ({ t, pages }: { t: Any; pages: string }) => (
  <div><p className="mb-1 text-xs text-muted-foreground">{[t.title || "Table", plural(t.rows.length, "row"), pages].filter(Boolean).join(", ")}</p>
    <div className="rounded-lg border"><Table><TableHeader><TableRow>{t.headers.map((h: string, i: number) => <TableHead key={i}>{h}</TableHead>)}</TableRow></TableHeader><TableBody>{t.rows.slice(0, 200).map((r: string[], i: number) => <TableRow key={i} title={t.row_refs[i]}>{r.map((c, j) => <TableCell key={j}>{c}</TableCell>)}</TableRow>)}</TableBody></Table></div>
    {t.rows.length > 200 && <p className="mt-1 text-xs text-muted-foreground">{t.rows.length - 200} more rows</p>}</div>
)
