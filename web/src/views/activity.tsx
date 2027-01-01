import { useState } from "react"
import { Loading, Pick, Problem } from "@/components/common"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { ms, useLoad, when, type Any } from "@/lib/api"
import { Waterfall } from "@/views/debugger"

const num = "text-right tabular-nums"

export function Activity({ id }: { id?: string }) {
  const [view, setView] = useState("stages")
  if (id) return <One id={id} />
  return <div className="space-y-5 text-sm"><Pick label="Show" value={view} onChange={setView} items={[["stages", "Speed of each step"], ["traces", "Recent operations"], ["logs", "Log"]]} />{view === "stages" ? <Stages /> : view === "traces" ? <Traces /> : <Logs path="/logs" />}</div>
}

function Stages() {
  const { data: m, error, reload } = useLoad("/metrics")
  if (error) return <Problem text={error} retry={reload} />
  if (!m) return <Loading />
  if (!m.window) return <p className="text-muted-foreground">Nothing recorded yet.</p>
  const q = m.kinds.question, errors = Object.values(m.kinds as Record<string, Any>).reduce((a, x) => a + x.errors, 0)
  return <div className="space-y-4"><p>{q ? `Half of the questions took under ${ms(q.p50)}, 95% under ${ms(q.p95)}. ` : ""}{errors} of the last {m.window} operations failed. {m.llm_tokens.input + m.llm_tokens.output > 0 && `The language model read ${m.llm_tokens.input.toLocaleString()} and wrote ${m.llm_tokens.output.toLocaleString()} tokens.`}</p>
    <Table><TableHeader><TableRow><TableHead>Step</TableHead><TableHead className={num}>Runs</TableHead><TableHead className={num}>Errors</TableHead><TableHead className={num}>Median</TableHead><TableHead className={num}>95%</TableHead></TableRow></TableHeader><TableBody>{m.stages.map((s: Any) => <TableRow key={s.component + s.name}><TableCell>{s.name.replaceAll("_", " ")}</TableCell><TableCell className={num}>{s.count}</TableCell><TableCell className={`${num} ${s.errors ? "text-destructive" : ""}`}>{s.errors}</TableCell><TableCell className={num}>{ms(s.p50)}</TableCell><TableCell className={num}>{ms(s.p95)}</TableCell></TableRow>)}</TableBody></Table></div>
}

function Traces() {
  const { data, error, reload } = useLoad<Any[]>("/traces?limit=100")
  if (error) return <Problem text={error} retry={reload} />
  if (!data) return <Loading />
  if (!data.length) return <p className="text-muted-foreground">Nothing recorded yet.</p>
  return <Table><TableHeader><TableRow><TableHead>Operation</TableHead><TableHead>Type</TableHead><TableHead>Result</TableHead><TableHead className={num}>Time</TableHead><TableHead>Started</TableHead></TableRow></TableHeader><TableBody>{data.map((t) => <TableRow key={t.id}><TableCell className="max-w-80 truncate"><a className="underline underline-offset-2" href={`#advanced/activity/${t.id}`}>{t.title || t.kind}</a></TableCell><TableCell>{t.kind.replaceAll("_", " ")}</TableCell><TableCell className={t.status === "ok" ? "" : "text-destructive"} title={t.error ?? ""}>{t.status === "ok" ? "Succeeded" : "Failed"}</TableCell><TableCell className={num}>{ms(t.ms)}</TableCell><TableCell>{when(t.started)}</TableCell></TableRow>)}</TableBody></Table>
}

function Logs({ path }: { path: string }) {
  const { data, error, reload } = useLoad<Any[]>(path)
  if (error) return <Problem text={error} retry={reload} />
  if (!data) return <Loading />
  if (!data.length) return <p className="text-muted-foreground">No log entries.</p>
  return <Table><TableHeader><TableRow><TableHead>Time</TableHead><TableHead>Level</TableHead><TableHead>Event</TableHead><TableHead>Details</TableHead></TableRow></TableHeader><TableBody>{data.map((l, i) => { const { ts, severity, component, event, request_id, trace_id, span_id, ...x } = l; void request_id; void span_id; void component; return <TableRow key={i} className="align-top"><TableCell className="tabular-nums">{new Date(ts).toLocaleTimeString()}</TableCell><TableCell className={severity === "ERROR" ? "text-destructive" : ""}>{severity.toLowerCase()}</TableCell><TableCell>{trace_id ? <a className="underline underline-offset-2" href={`#advanced/activity/${trace_id}`}>{event.replaceAll("_", " ")}</a> : event.replaceAll("_", " ")}</TableCell><TableCell className="min-w-72 whitespace-normal font-mono text-xs text-muted-foreground break-all">{Object.entries(x).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join(" ")}</TableCell></TableRow> })}</TableBody></Table>
}

function One({ id }: { id: string }) {
  const { data: t, error, reload } = useLoad(`/traces/${id}`)
  if (error) return <Problem text={error} retry={reload} />
  if (!t) return <Loading rows={5} />
  return <div className="space-y-6 text-sm"><div className="flex flex-wrap items-center gap-3"><Button variant="ghost" size="sm" nativeButton={false} render={<a href="#advanced/activity" />}>Activity</Button><h1 className="text-lg font-semibold">{t.title || t.kind}</h1>{t.detail.queries && <Button variant="outline" size="sm" nativeButton={false} render={<a href={`#advanced/debugger/${id}`} />}>Open in debugger</Button>}</div>{t.error && <Problem text={t.error} />}<Waterfall t={t} /><Logs path={`/logs?trace_id=${id}`} /></div>
}
