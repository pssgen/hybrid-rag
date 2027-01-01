import { ArrowUpIcon, CheckIcon, ChevronRightIcon, CircleAlertIcon, MinusIcon, PaperclipIcon, RotateCcwIcon, XIcon } from "lucide-react"
import { Fragment, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import type { Chat } from "@/App"
import { Loading, Pick, Problem } from "@/components/common"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupTextarea } from "@/components/ui/input-group"
import { Spinner } from "@/components/ui/spinner"
import { api, plural, problem, useLoad, type Any } from "@/lib/api"
import { JobList, UploadArea, useJobs, useUpload } from "@/views/documents"

export function Ask({ chat, model }: { chat: Chat; model: Any }) {
  const { turns, setTurns } = chat
  const agents = useLoad<Any[]>("/agents")
  const docs = useLoad<Any[]>("/documents")
  const jobs = useJobs(docs.reload)
  const { pick, input } = useUpload(jobs.poll)
  const [text, setText] = useState("")
  const [busy, setBusy] = useState(false)
  const end = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLTextAreaElement>(null)
  const agent = agents.data?.find((x) => x.id === chat.agent) ?? agents.data?.[0]
  useEffect(() => { if (turns.length) end.current?.scrollIntoView({ block: "end" }) }, [turns.length, turns.at(-1)?.a, turns.at(-1)?.error])

  async function send(question: string) {
    const q = question.trim()
    if (q.length < 2 || busy) return
    setText(""); setBusy(true)
    const id = Date.now()
    const patch = (p: Any) => setTurns((ts) => ts.map((t) => (t.id === id ? { ...t, ...p } : t)))
    setTurns((ts) => [...ts, { id, q, stage: "Reading the question" }])
    try {
      const r = await fetch("/api/ask", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ question: q, chat: chat.id, agent: agent?.id }) })
      if (!r.ok || !r.body) throw new Error(problem(await r.json().catch(() => null), r.status))
      const rd = r.body.pipeThrough(new TextDecoderStream()).getReader()
      let buf = "", done = false
      for (;;) {
        const x = await rd.read()
        if (x.done) break
        const lines = (buf += x.value).split("\n")
        buf = lines.pop()!
        for (const l of lines) {
          const { event, data } = JSON.parse(l)
          if (event === "error") throw new Error(data.detail)
          if (event === "progress") patch({ stage: data })
          if (event === "sources") patch({ sources: data })
          if (event === "partial") patch({ partial: data })
          if (event === "answer") { patch({ a: data }); done = true }
        }
      }
      if (!done) throw new Error("The connection closed before the answer was finished.")
    } catch (e) {
      patch({ error: e instanceof TypeError ? "The app is not responding. Check that it is still running." : (e as Error).message })
    }
    setBusy(false)
    box.current?.focus()
  }

  if (docs.error) return <div className="mx-auto w-full max-w-3xl p-6"><Problem text={docs.error} retry={docs.reload} /></div>
  if (!docs.data) return <div className="mx-auto w-full max-w-3xl p-6"><Loading /></div>
  const empty = !docs.data.length
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col px-4 sm:px-6">
      {input}
      {empty && !turns.length ? (
        <div className="flex flex-1 flex-col justify-center gap-5 py-10">
          <div><h1 className="text-2xl font-semibold tracking-tight">Ask your documents</h1><p className="mt-1 text-muted-foreground">Add files first. Every answer then shows where it comes from.</p></div>
          <UploadArea onChange={jobs.poll} samples />
          <JobList {...jobs} />
        </div>
      ) : (
        <>
          <div className={turns.length ? "flex-1 divide-y" : "flex flex-1 flex-col justify-end pb-4 sm:flex-none sm:pt-[26vh]"}>
            {!turns.length && <h1 className="text-2xl font-semibold tracking-tight">What do you want to know?</h1>}
            {turns.map((t) => <Turn key={t.id} t={t} retry={() => { setTurns((ts) => ts.filter((x) => x !== t)); void send(t.q) }} />)}
            <div ref={end} className="scroll-mb-56" />
          </div>
          <div className={`sticky bottom-0 bg-background pt-2 pb-4 `}>
            <JobList {...jobs} compact />
            <InputGroup className="rounded-xl">
              <InputGroupTextarea ref={box} value={text} rows={1} maxLength={2000} autoFocus aria-label="Question" placeholder="Ask a question" className="max-h-48 min-h-11 text-base sm:text-sm" onChange={(e) => { if (!text && !busy) void api(`/prepare?agent=${agent?.id ?? ""}`, { method: "POST" }).catch(() => {}); setText(e.target.value) }}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(text) } }} />
              <InputGroupAddon align="block-end">
                <InputGroupButton size="icon-sm" aria-label="Add documents" title="Add documents" onClick={pick}><PaperclipIcon /></InputGroupButton>
                {agents.data && agent && <Pick size="sm" className="max-w-44 border-0" label="Agent" value={agent.id} onChange={(v) => { if (v === "+") location.hash = "agents"; else chat.setAgent(v) }} items={[...agents.data.map((x): [string, string] => [x.id, x.name]), ["+", "Manage agents"]]} />}
                {turns.length > 0 && <InputGroupButton onClick={() => { if (!busy) chat.restart() }}>New chat</InputGroupButton>}
                <InputGroupButton variant="default" size="icon-sm" className="ml-auto rounded-full aria-disabled:opacity-50" aria-label="Ask" aria-disabled={busy || text.trim().length < 2} onClick={() => void send(text)}>{busy ? <Spinner /> : <ArrowUpIcon />}</InputGroupButton>
              </InputGroupAddon>
            </InputGroup>
            {model && !model.provider && <p className="mt-2 text-xs text-muted-foreground">You will see the passages that fit best. <a href="#model" className="underline underline-offset-2">Connect a model</a> to get written answers.</p>}
          </div>
        </>
      )}
    </div>
  )
}

/** Answers from before the last big change kept their quotes under another name. */
const quotesOf = (a: Any): Any[] => a.quotes ?? (a.claims ?? []).map((c: Any) => ({ ...c, found: c.quote_start != null, start: c.quote_start, end: c.quote_end }))

function Turn({ t, retry }: { t: Any; retry: () => void }) {
  const [open, setOpen] = useState<number | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const a = t.a
  const show = (n: number) => { setOpen(n); requestAnimationFrame(() => list.current?.querySelector(`[data-n="${n}"]`)?.scrollIntoView({ block: "nearest" })) }
  const quotes = a ? quotesOf(a).filter((q) => q.found && a.hits[q.source - 1]) : []
  const cited = [...new Set<number>(quotes.map((q) => q.source))].sort((x, y) => x - y)
  const passages: Any[] = a?.passages ?? [], unsure: string[] = a?.account?.unconfirmed ?? []
  return (
    <article className="space-y-4 py-7">
      <h2 className="font-medium text-muted-foreground">{t.q}</h2>
      {t.error ? <Problem text={t.error} retry={retry} /> : !a ? <Waiting t={t} /> : a.method === "passages" ? (
        <>
          {a.error ? <Problem text={`${a.error} No answer was written.`} retry={retry} /> : <p className="text-pretty">{passages.length ? "These passages fit your question best." : "No passage fits this question."} A model is needed for written answers. <a href="#model" className="underline underline-offset-2">Connect a model</a></p>}
          {passages.length > 0 && <div className="divide-y rounded-lg border">{passages.map((s) => <Source key={s.n} s={s} quotes={[]} open={open === s.n || (open === null && s.n === 1)} toggle={() => setOpen(open === s.n || (open === null && s.n === 1) ? 0 : s.n)} />)}</div>}
          <Account a={a} />
        </>
      ) : (
        <>
          <div><p className="text-lg leading-relaxed text-pretty whitespace-pre-line break-words">{a.kind === "chat" && !cited.length ? a.answer : <Cited text={a.answer} known={cited} show={show} />}</p>{!a.answerable && a.reason && <p className="mt-1 text-sm text-muted-foreground">{a.reason}</p>}</div>
          {unsure.length > 0 && <Alert><CircleAlertIcon className="text-amber-700 dark:text-amber-400" /><AlertTitle>{a.doubts?.length || !a.quotes ? "Could not confirm" : "Please note"}</AlertTitle><AlertDescription><ul className="space-y-1">{unsure.slice(0, 5).map((x, i) => <li key={i} className="break-words">{x}</li>)}</ul></AlertDescription></Alert>}
          {a.limited && <p className="text-sm"><a href="#model" className="underline underline-offset-2">Connect a model</a> for free conversation and for changing an answer.</p>}
          {cited.length > 0 && (
            <div ref={list} className="divide-y rounded-lg border">
              {cited.map((n) => <Source key={n} s={{ ...a.hits[n - 1], n }} quotes={quotes.filter((q) => q.source === n)} open={open === n} toggle={() => setOpen(open === n ? null : n)} />)}
            </div>
          )}
          <Account a={a} />
        </>
      )}
    </article>
  )
}

/** The answer with its [1] marks as buttons that open the source. */
const Cited = ({ text, known, show }: { text: string; known: number[]; show: (n: number) => void }) => (
  <>{text.split(/(\s*\[\d+\])/).map((part, i) => { const n = Number(/^\s*\[(\d+)\]$/.exec(part)?.[1]); return !n ? part : known.includes(n) ? <Cite key={i} n={n} onClick={() => show(n)} /> : null })}</>
)

/** Where the answer probably is, then the answer while it is being written. */
const Waiting = ({ t }: { t: Any }) => (
  <div className="space-y-3">
    {t.partial && <p className="text-lg leading-relaxed whitespace-pre-line break-words">{t.partial.replace(/\s*\[\d*\]?/g, "")}</p>}
    <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status"><Spinner />{t.stage}</p>
    {t.sources?.length > 0 && <ul className="divide-y rounded-lg border text-sm">{t.sources.map((s: Any, i: number) => <li key={i} className="truncate px-3 py-2.5 text-muted-foreground">{[s.title, (s.heading || "").split(" > ").at(-1), s.page ? `page ${s.page}` : ""].filter((x, j, a) => x && a.indexOf(x) === j).join(", ")}</li>)}</ul>}
  </div>
)

const Cite = ({ n, onClick }: { n: number; onClick: () => void }) => <button onClick={onClick} aria-label={`Show source ${n}`} className="ml-1 inline-flex h-5 min-w-5 items-center justify-center rounded bg-secondary px-1 align-middle text-xs font-medium text-secondary-foreground outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring">{n}</button>

function Source({ s, quotes, open, toggle }: { s: Any; quotes: Any[]; open: boolean; toggle: () => void }) {
  const at = quotes[0] ?? s, section = (at.heading || "").split(" > ").at(-1)
  // overlapping quotes are marked once
  const marks = [...quotes].sort((x, y) => x.start - y.start).reduce<[number, number][]>((m, q) => { const l = m.at(-1); if (l && q.start <= l[1]) l[1] = Math.max(l[1], q.end); else m.push([q.start, q.end]); return m }, [])
  return (
    <Collapsible open={open} onOpenChange={toggle} data-n={s.n}>
      <CollapsibleTrigger className="flex w-full items-center gap-2 rounded-lg px-3 py-2.5 text-left text-sm outline-none hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring">
        <Badge variant="secondary">{s.n}</Badge>
        <span className="min-w-0 flex-1 truncate">{s.title}<span className="text-muted-foreground">{[section && section !== s.title ? section : "", at.page ? `page ${at.page}` : ""].filter(Boolean).map((x) => ", " + x).join("")}</span></span>
        <ChevronRightIcon className={`size-4 shrink-0 text-muted-foreground transition-transform ${open ? "rotate-90" : ""}`} />
      </CollapsibleTrigger>
      <CollapsibleContent>
        <div className="space-y-3 px-3 pb-3 text-sm">
          <div className="max-h-72 overflow-auto whitespace-pre-wrap text-muted-foreground break-words">
            {marks.map(([x, y], i) => <Fragment key={i}>{s.text.slice(i ? marks[i - 1][1] : 0, x)}<mark ref={i ? undefined : toMark} className="rounded-sm bg-yellow-200 text-black dark:bg-yellow-300">{s.text.slice(x, y)}</mark></Fragment>)}{s.text.slice(marks.at(-1)?.[1] ?? 0)}
          </div>
          <a href={`#documents/${s.doc}`} className="inline-block underline underline-offset-2">Open document</a>
        </div>
      </CollapsibleContent>
    </Collapsible>
  )
}

/** Scrolls the passage, not the page, to its first mark. */
const toMark = (m: HTMLElement | null) => { const box = m?.parentElement; if (m && box) box.scrollTop = m.offsetTop - box.offsetTop - 48 }

const MARK = { done: [CheckIcon, "text-emerald-700 dark:text-emerald-400", "Done"], retry: [RotateCcwIcon, "text-amber-700 dark:text-amber-400", "Tried again"], skipped: [MinusIcon, "text-muted-foreground", "Skipped"], failed: [XIcon, "text-destructive", "Did not work"] } as const

function Account({ a }: { a: Any }) {
  const acc = a.account
  if (!acc) return null
  return (
    <div className="text-sm">
      <Collapsible>
        <CollapsibleTrigger className="group flex items-center gap-1.5 rounded text-left text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
          <ChevronRightIcon className="size-4 shrink-0 transition-transform group-data-panel-open:rotate-90" />{acc.summary}
        </CollapsibleTrigger>
        <CollapsibleContent>
          <ol className="mt-3 space-y-2 pl-1">
            {acc.steps.map((s: Any, i: number) => { const [Icon, color, label] = MARK[s.state as keyof typeof MARK]; return <li key={i} className="flex gap-2"><Icon className={`mt-0.5 size-4 shrink-0 ${color}`} aria-label={label} /><span className="text-pretty break-words">{s.text}</span></li> })}
          </ol>
          {a.trace_id && <Button variant="link" size="sm" className="mt-2 px-1" nativeButton={false} render={<a href={`#advanced/debugger/${a.trace_id}`} />}>Every detail of this search</Button>}
        </CollapsibleContent>
      </Collapsible>
    </div>
  )
}

export const added = (r: Any[]) => {
  const bad = r.filter((x) => x.error), dup = r.filter((x) => x.duplicate).length, n = r.length - bad.length - dup
  for (const b of bad) toast.error(`${b.filename}: ${b.error}`)
  if (n) toast.success(`${plural(n, "document")} added.`)
  else if (dup) toast.info(dup === 1 ? "This document is already here." : "These documents are already here.")
}
