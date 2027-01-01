import { useState, type ReactNode } from "react"
import { Loading, Pick, Problem } from "@/components/common"
import { Badge } from "@/components/ui/badge"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { ms, pct, plural, useLoad, when, type Any } from "@/lib/api"

const METHOD: Record<string, string> = { vector: "Meaning", bm25: "Keywords", exact: "Names and codes", graph: "Linked names" }
const CHECK: Record<string, string> = { source_exists: "source exists", quote_in_source: "quote found", numbers_match: "numbers match", entailed: "meaning supported", cells_match: "cells match", recalculated: "recalculated" }
const good = "text-emerald-700 dark:text-emerald-400", bad = "text-destructive"
const num = "text-right tabular-nums"

export function Debugger({ id }: { id?: string }) {
  const list = useLoad<Any[]>("/traces?limit=200", [id])
  if (list.error) return <Problem text={list.error} retry={list.reload} />
  if (!list.data) return <Loading />
  const qs = list.data.filter((t) => t.kind === "question" || t.kind === "evaluation_question" || t.id === id).slice(0, 100)
  const at = id || (qs.find((t) => t.kind === "question") ?? qs[0])?.id
  if (!at) return <p className="text-sm text-muted-foreground">Ask a question first. Every step of its search will show up here.</p>
  return (
    <div className="space-y-6">
      <Pick label="Question" className="w-full max-w-xl" value={at} onChange={(v) => { location.hash = `advanced/debugger/${v}` }} items={[...(qs.some((t) => t.id === at) ? [] : [[at, "Selected question"] as [string, string]]), ...qs.map((t): [string, string] => [t.id, `${t.title}${t.kind === "question" ? "" : " (evaluation)"}`])]} />
      <Trace key={at} id={at} />
    </div>
  )
}

const Stage = ({ n, title, note, children }: { n: number; title: string; note: string; children: ReactNode }) => (
  <section className="border-t pt-5"><h2 className="font-semibold">{n}. {title}</h2><p className="mb-3 text-sm text-muted-foreground">{note}</p>{children}</section>
)

function Trace({ id }: { id: string }) {
  const { data: t, error, reload } = useLoad(`/traces/${id}`)
  const [pass, setPass] = useState<string | null>(null), [query, setQuery] = useState("0"), [round, setRound] = useState<string | null>(null)
  if (error) return <Problem text={error} retry={reload} />
  if (!t) return <Loading rows={5} />
  const top = t.detail
  if (!top.queries) return <div className="space-y-4">{t.error && <Problem text={t.error} />}<Waterfall t={t} /></div>
  const attempts: Any[] = top.attempts ?? [], chosen = Math.max(attempts.findIndex((a) => a.chosen), 0), k = pass == null ? chosen : +pass
  const d = attempts[k] && !attempts[k].chosen ? attempts[k].detail : top
  const used = new Map<string, number>(d.context.flatMap((c: Any, i: number) => [[c.id, i + 1], [c.matched, i + 1]]))
  const chunk = (i: string) => d.chunks[i] ?? d.context.find((c: Any) => c.id === i) ?? { title: i, heading: "", snippet: "" }
  const name = (c: Any) => [c.title, c.heading?.split(" > ").at(-1)].filter(Boolean).join(", ")
  const q = d.queries[+query] ?? d.queries[0], ri = round == null ? d.rounds.length - 1 : Math.min(+round, d.rounds.length - 1), r = d.rounds[ri]
  const fused = Object.fromEntries(r.fused.map((f: Any) => [f.id, f])), methods: string[] = d.config.methods
  const a = top.answer, s = d.sufficiency, claims = a ? [...a.claims, ...a.rejected].filter((c: Any) => c.source) : []
  return (
    <div className="space-y-7 text-sm">
      <div><h1 className="text-lg font-semibold text-balance">{top.original}</h1><p className="text-muted-foreground">{when(t.started)}, {ms(t.ms)}</p>{a && <p className="mt-2 max-w-prose"><strong className="font-medium">{a.answer}</strong> <span className="text-muted-foreground">{pct(a.confidence)} confidence. {a.reason}</span></p>}</div>
      {top.plan && <div><p>{top.account?.steps[0]?.text}</p>{attempts.length > 1 && <div className="mt-2"><Pick label="Search" value={String(k)} onChange={(v) => { setPass(v); setQuery("0"); setRound(null) }} items={attempts.map((x, i): [string, string] => [String(i), `Search ${i + 1}: ${x.label}${x.chosen ? " (used)" : ""}`])} />{attempts[k].weakness && <p className="mt-2 text-muted-foreground">Not good enough: {attempts[k].weakness}</p>}</div>}</div>}
      <Stage n={1} title="Query" note="How the question was understood and what was searched">
        <Table><TableHeader><TableRow><TableHead>Searched for</TableHead><TableHead>Why</TableHead><TableHead className={num}>Weight</TableHead></TableRow></TableHeader><TableBody>{d.queries.map((x: Any, i: number) => <TableRow key={i}><TableCell className="whitespace-normal">{x.text}</TableCell><TableCell className="text-muted-foreground">{x.kind}</TableCell><TableCell className={num}>{x.weight}</TableCell></TableRow>)}</TableBody></Table>
        {d.hops.map((h: Any, i: number) => <p key={i} className="mt-3 max-w-prose">“{h.question}” {h.answer ? <><strong className="font-medium">{h.answer}</strong>{h.how === "inferred" && " (worked out)"}<span className="text-muted-foreground">, so the next question is “{h.next}”</span></> : <span className={bad}>had no answer, so the chain stopped</span>}</p>)}
      </Stage>
      <Stage n={2} title="Candidates" note="What each method found. Numbered passages became evidence.">
        {d.queries.length > 1 && <Pick label="Query" className="mb-4 w-full max-w-xl" value={query} onChange={setQuery} items={d.queries.map((x: Any, i: number): [string, string] => [String(i), `${x.text} (${x.kind})`])} />}
        <div className="grid gap-x-8 gap-y-6 sm:grid-cols-2 lg:grid-cols-4">{Object.entries(q.results as Record<string, Any[]>).map(([m, hits]) => (
          <div key={m} className="min-w-0"><h3 className="mb-1 font-medium">{METHOD[m]} <span className="font-normal text-muted-foreground">{hits.length}</span></h3>
            {!hits.length && <p className="text-muted-foreground">Nothing found</p>}
            <ol className="divide-y">{hits.slice(0, 8).map((x) => <li key={x.id} className="flex items-baseline gap-2 py-1.5" title={chunk(x.id).snippet}><span className="w-4 shrink-0 text-right text-muted-foreground tabular-nums">{x.rank}</span><span className="min-w-0 flex-1 truncate">{name(chunk(x.id))}</span>{used.has(x.id) && <Badge variant="secondary">{used.get(x.id)}</Badge>}<span className="text-muted-foreground tabular-nums">{x.score.toFixed(x.score < 10 ? 2 : 1)}</span></li>)}</ol></div>))}</div>
      </Stage>
      <Stage n={3} title="Reranking" note="How the order changed after a second model read each passage">
        {d.rounds.length > 1 && <Pick label="Round" className="mb-3" value={String(ri)} onChange={setRound} items={d.rounds.map((x: Any, i: number): [string, string] => [String(i), `Round ${i + 1}: ${x.reason}`])} />}
        <p className="mb-2 text-muted-foreground">Judged against “{r.question}”</p>
        <Table><TableHeader><TableRow><TableHead className={num}>Now</TableHead><TableHead className={num}>Before</TableHead><TableHead className={num}>Change</TableHead><TableHead>Passage</TableHead>{methods.map((m) => <TableHead key={m} className={num}>{METHOD[m]}</TableHead>)}<TableHead className={num}>Score</TableHead></TableRow></TableHeader>
          <TableBody>{r.reranked.slice(0, 14).map((x: Any) => { const up = x.was - x.rank; return <TableRow key={x.id}><TableCell className={num}>{x.rank}</TableCell><TableCell className={`${num} text-muted-foreground`}>{x.was}</TableCell><TableCell className={`${num} ${up > 0 ? good : up < 0 ? bad : "text-muted-foreground"}`}>{up > 0 ? `▲ ${up}` : up < 0 ? `▼ ${-up}` : "–"}</TableCell><TableCell title={chunk(x.id).snippet}>{name(chunk(x.id))} {used.has(x.id) && <Badge variant="secondary">{used.get(x.id)}</Badge>}</TableCell>{methods.map((m) => <TableCell key={m} className={`${num} text-muted-foreground`}>{fused[x.id]?.ranks[m] ?? "–"}</TableCell>)}<TableCell className={num}>{x.score ?? "–"}</TableCell></TableRow> })}</TableBody></Table>
      </Stage>
      <Stage n={4} title="Evidence" note={`${plural(d.context.length, "passage")} with ${d.context.reduce((x: number, c: Any) => x + c.tokens, 0)} tokens went to the answer step`}>
        <p className="mb-2"><span className={s.sufficient ? good : bad}>{s.sufficient ? "Judged sufficient." : "Judged insufficient."}</span> <span className="text-muted-foreground">Covers {pct(s.coverage)} of the question's words. Reader margin {s.reader_margin}, best rerank score {s.top_rerank}.{s.missing_identifiers.length > 0 && ` Not found: ${s.missing_identifiers.join(", ")}.`}</span></p>
        {d.context.map((c: Any, i: number) => <Collapsible key={c.id} className="border-t"><CollapsibleTrigger className="flex w-full gap-2 rounded py-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring"><Badge variant="secondary">{i + 1}</Badge><span className="min-w-0 flex-1 truncate">{name(c)}{c.page ? `, page ${c.page}` : ""}</span><span className="text-muted-foreground">{c.tokens} tokens</span></CollapsibleTrigger><CollapsibleContent><p className="pb-3 whitespace-pre-wrap text-muted-foreground break-words">{c.text}</p></CollapsibleContent></Collapsible>)}
        {d.dropped.length > 0 && <p className="mt-2 text-muted-foreground">Left out: {d.dropped.slice(0, 6).map((x: Any) => `${x.title} (${x.duplicate_of ? "repeats another passage" : x.reason})`).join(", ")}{d.dropped.length > 6 && ` and ${d.dropped.length - 6} more`}.</p>}
      </Stage>
      {a && <Stage n={5} title="Checks" note={`Answer from: ${a.method === "table" ? "a table" : a.method === "extractive" ? "quotes" : "the language model"}`}>
        {claims.length ? <Table><TableHeader><TableRow><TableHead>Result</TableHead><TableHead>Statement</TableHead><TableHead>Checks</TableHead><TableHead className={num}>Support</TableHead></TableRow></TableHeader><TableBody>{claims.map((c: Any, i: number) => <TableRow key={i} className="align-top"><TableCell className={c.status === "verified" ? good : bad}>{c.status === "verified" ? "Passed" : c.status === "contradicted" ? "Contradicted" : "Failed"}</TableCell><TableCell className="min-w-64 whitespace-normal">{c.text} <Badge variant="secondary">{c.source}</Badge>{c.reason && <span className={`block ${bad}`}>{c.reason}</span>}{c.quote && c.quote !== c.text && <span className="block text-muted-foreground">Quote: “{c.quote}”</span>}</TableCell><TableCell>{Object.entries(c.checks).map(([n, v]) => <span key={n} className={`block ${v ? "text-muted-foreground" : bad}`}>{v ? "✓" : "✗"} {CHECK[n] ?? n}</span>)}</TableCell><TableCell className={num}>{pct(c.entailment)}</TableCell></TableRow>)}</TableBody></Table> : <p className="text-muted-foreground">No statement was made. {a.reason}</p>}
      </Stage>}
      <Stage n={a ? 6 : 5} title="Timing" note={`${plural(t.spans.length, "step")}, trace ${t.id.slice(0, 12)}`}><Waterfall t={t} /></Stage>
    </div>
  )
}

export function Waterfall({ t }: { t: Any }) {
  const total = Math.max(t.ms, 1), depth: Record<string, number> = {}
  t.spans.forEach((s: Any) => { depth[s.id] = (depth[s.parent] ?? -1) + 1 })
  return (
    <div className="grid grid-cols-[minmax(110px,220px)_minmax(0,1fr)_64px] items-center gap-x-3 gap-y-0.5 text-xs">
      {t.spans.slice(0, 200).map((s: Any) => <div key={s.id} className="contents" title={s.error || Object.entries(s.attrs).map(([k, v]) => `${k}: ${v}`).join("\n")}>
        <span className={`truncate ${s.error ? bad : ""}`} style={{ paddingLeft: depth[s.id] * 10 }}>{s.name.replaceAll("_", " ")}</span>
        <span className="relative h-3"><i className={`absolute h-full min-w-0.5 rounded-sm ${s.error ? "bg-destructive" : "bg-primary/60"}`} style={{ left: `${Math.min((s.offset / total) * 100, 99.5)}%`, width: `${Math.min((s.ms / total) * 100, 100)}%` }} /></span>
        <span className={`${num} text-muted-foreground`}>{ms(s.ms)}</span></div>)}
    </div>
  )
}
