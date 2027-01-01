import { PlusIcon } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { Act, Confirm, Loading, Pick, Problem } from "@/components/common"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty"
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import { api, collectionName, follow, ms, pct, plural, useLoad, when, type Any } from "@/lib/api"

type Row = [string, string, ((x: Any) => string)?, number?]
const METRICS: Row[] = [["correct", "Correct answers"], ["answer_precision", "Right when it answers"], ["abstention_accuracy", "Right to answer or refuse"], ["refused_unanswerable", "Unanswerable refused"], ["wrongly_refused", "Wrongly refused", undefined, -1], ["faithfulness", "Faithfulness"], ["citation_accuracy", "Citation accuracy"], ["relevancy", "Answer relevancy"], ["conflicts_found", "Conflicts found"],
  ["recall", "Recall@5"], ["precision", "Precision@5"], ["mrr", "MRR"], ["ndcg", "NDCG@5"], ["map", "MAP"], ["multi_hop_coverage", "Multi-hop coverage"], ["context_precision", "Context precision"], ["context_recall", "Context recall"], ["context_tokens", "Context tokens", (x) => String(Math.round(x)), -1], ["searches_per_question", "Searches per question", (x) => x.toFixed(2), -1], ["retrieval_ms", "Search time", ms, -1], ["answer_ms", "Answer time", ms, -1]]
const SPLIT: [string, string][] = [["", "All questions"], ["test", "Test questions"], ["dev", "Development questions"], ["phase1", "First version's questions"]]
const num = "text-right tabular-nums"

export function Evaluation({ id }: { id?: string }) {
  const sets = useLoad<Any[]>("/datasets")
  const [ds, setDs] = useState(""), [tab, setTab] = useState("compare")
  if (id) return <Run id={id} />
  if (sets.error) return <Problem text={sets.error} retry={sets.reload} />
  if (!sets.data) return <Loading />
  if (!sets.data.length) return <Empty className="border"><EmptyHeader><EmptyTitle>No question sets yet</EmptyTitle><EmptyDescription>The benchmark has 83 questions about invented documents, including tables, scans, contradictions and questions that cannot be answered.</EmptyDescription></EmptyHeader><EmptyContent><Act run={async () => { const r = await api("/sample", { json: {} }); for (const j of r.jobs) await follow(j); await sets.reload() }}>Load the benchmark</Act></EmptyContent></Empty>
  const d = sets.data.find((s) => s.id === ds) ?? sets.data[0]
  return (
    <Tabs value={tab} onValueChange={(v) => setTab(String(v))} className="gap-5">
      <div className="flex flex-wrap items-center gap-3"><Pick label="Question set" value={d.id} onChange={setDs} items={sets.data.map((s): [string, string] => [s.id, `${s.name}, ${plural(s.cases, "question")}`])} /><TabsList variant="line"><TabsTrigger value="compare">Results</TabsTrigger><TabsTrigger value="run">New run</TabsTrigger><TabsTrigger value="questions">Questions</TabsTrigger></TabsList></div>
      <TabsContent value="compare"><Compare key={d.id} ds={d.id} start={() => setTab("run")} /></TabsContent>
      <TabsContent value="run"><NewRun ds={d.id} done={() => setTab("compare")} /></TabsContent>
      <TabsContent value="questions"><Questions key={d.id} d={d} changed={sets.reload} /></TabsContent>
    </Tabs>
  )
}

function Compare({ ds, start }: { ds: string; start: () => void }) {
  const runs = useLoad<Any[]>(`/runs?dataset=${ds}`)
  const [sel, setSel] = useState<string[] | null>(null)
  if (runs.error) return <Problem text={runs.error} retry={runs.reload} />
  if (!runs.data) return <Loading />
  if (!runs.data.length) return <p className="text-sm text-muted-foreground">No runs yet. <Button variant="link" className="px-0" onClick={start}>Start one</Button></p>
  const on = sel ?? runs.data.slice(0, 4).map((r) => r.id), rs = runs.data.filter((r) => on.includes(r.id)).reverse()
  const mixed = new Set(rs.map((r) => `${r.split}/${r.questions}`)).size > 1
  return (
    <div className="space-y-8 text-sm">
      {rs.length > 0 && <div>{mixed && <p className="mb-2 text-amber-700 dark:text-amber-400">These runs used different questions, so their numbers cannot be compared directly.</p>}
        <Table><TableHeader><TableRow><TableHead>Measure</TableHead>{rs.map((r) => <TableHead key={r.id} className={num}>{r.name}</TableHead>)}</TableRow></TableHeader>
          <TableBody>{METRICS.filter(([k]) => rs.some((r) => r.metrics[k] != null)).map(([k, t, f, dir = 1]) => { const vs = rs.map((r) => r.metrics[k]), ok = vs.filter((v) => v != null), best = dir > 0 ? Math.max(...ok) : Math.min(...ok); return <TableRow key={k}><TableCell>{t}</TableCell>{vs.map((v, i) => <TableCell key={i} className={`${num} ${!mixed && rs.length > 1 && v === best && new Set(ok).size > 1 ? "font-semibold" : "text-muted-foreground"}`}>{v == null ? "–" : f ? f(v) : pct(v, 1)}</TableCell>)}</TableRow> })}</TableBody></Table></div>}
      <div><h2 className="mb-2 font-semibold">All runs</h2>
        <Table><TableHeader><TableRow><TableHead><span className="sr-only">Compare</span></TableHead><TableHead>Setup</TableHead><TableHead>Splitting</TableHead><TableHead>Questions</TableHead><TableHead>Date</TableHead><TableHead /></TableRow></TableHeader>
          <TableBody>{runs.data.map((r) => <TableRow key={r.id}><TableCell><Checkbox aria-label={`Compare ${r.name}`} checked={on.includes(r.id)} onCheckedChange={(c) => setSel(c ? [...on, r.id] : on.filter((x) => x !== r.id))} /></TableCell><TableCell><a className="underline underline-offset-2" href={`#advanced/evaluation/${r.id}`}>{r.name}</a></TableCell><TableCell>{r.chunking.strategy.replace("_", "-")}</TableCell><TableCell>{r.questions} ({r.split.join(", ")})</TableCell><TableCell>{when(r.at)}</TableCell><TableCell className="text-right"><Confirm title="Delete this run?" text="Its results are removed for good." action="Delete" run={async () => { await api(`/runs/${r.id}`, { method: "DELETE" }); await runs.reload() }}>Delete</Confirm></TableCell></TableRow>)}</TableBody></Table></div>
    </div>
  )
}

function NewRun({ ds, done }: { ds: string; done: () => void }) {
  const opt = useLoad("/options")
  const [on, setOn] = useState<string[]>(["preset:Orchestrator", "preset:Fixed default"]), [split, setSplit] = useState(""), [mode, setMode] = useState("extractive"), [stage, setStage] = useState("")
  if (opt.error) return <Problem text={opt.error} retry={opt.reload} />
  if (!opt.data) return <Loading />
  const o = opt.data, short = (m: string) => m.split("/").at(-1)!
  const groups: [string, string, string[], (x: string) => string][] = [["preset", "Search", o.presets, (x) => x], ["chunk", "Splitting", Object.keys(o.strategies), (x) => x.replace("_", "-")], ["embed", "Embedding model", o.embed_models, short], ["rerank", "Reranking model", o.rerank_models, short], ["depth", "Candidates per method", ["10", "30", "60", "100"], (x) => x]]
  const variants = on.map((x) => { const [k, ...r] = x.split(":"), v = r.join(":"); return k === "preset" ? { name: v, preset: v } : k === "chunk" ? { name: `Split: ${v.replace("_", "-")}`, chunking: { strategy: v } } : k === "embed" ? { name: short(v), chunking: { embed_model: v } } : k === "rerank" ? { name: short(v), retrieval: { rerank_model: v } } : { name: `${v} candidates`, retrieval: { depth: +v } } })
  return (
    <div className="space-y-6 text-sm">
      <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-5">{groups.map(([k, t, items, f]) => <fieldset key={k} className="space-y-2"><legend className="mb-2 font-medium">{t}</legend>{items.map((x) => <Label key={x} className="font-normal"><Checkbox checked={on.includes(`${k}:${x}`)} onCheckedChange={(c) => setOn(c ? [...on, `${k}:${x}`] : on.filter((y) => y !== `${k}:${x}`))} />{f(x)}</Label>)}</fieldset>)}</div>
      <p className="max-w-prose text-muted-foreground">Every choice outside the first column changes one thing in the fixed default. A model used for the first time is downloaded.</p>
      <div className="flex flex-wrap items-center gap-2"><Pick label="Questions" value={split} onChange={setSplit} items={SPLIT} /><Pick label="Answers" value={mode} onChange={setMode} items={[["extractive", "Answer with quotes"], ["model", "Answer with the connected model"], ["", "Search only"]]} />
        <Act disabled={!variants.length || variants.length > 20} run={async () => { const r = await api("/evaluate", { json: { dataset: ds, variants, provider: mode || null, split: split ? [split] : null } }); await follow(r.job, (j) => setStage(j.stage)); setStage(""); done() }}>Run {plural(variants.length, "setup")}</Act></div>
      {stage && <p role="status" className="text-muted-foreground">{stage}</p>}
      <div className="border-t pt-5"><h2 className="font-semibold">Confidence</h2><p className="mb-3 max-w-prose text-muted-foreground">Fits the confidence score to how often answers turn out right. It is kept only if it also improves the test questions.</p><Act variant="outline" run={async () => { const r = await api(`/calibrate/${ds}`, { json: {} }); const j = (await follow(r.job, (x) => setStage(x.stage)))!.result; setStage(`${j.kept ? "Kept" : "Not kept"}: error on ${j.tested_on} test answers was ${j.brier_before}, now ${j.brier_after} (Brier score, lower is better).`) }}>Calibrate</Act></div>
    </div>
  )
}

function Questions({ d, changed }: { d: Any; changed: () => void }) {
  const cs = useLoad<Any[]>(`/datasets/${d.id}/cases`)
  const [edit, setEdit] = useState<Any | null>(null), [make, setMake] = useState(false), [name, setName] = useState("")
  const opt = useLoad("/options"), [col, setCol] = useState("default")
  if (cs.error) return <Problem text={cs.error} retry={cs.reload} />
  if (!cs.data) return <Loading />
  const open = (c?: Any) => setEdit({ id: c?.id, q: c?.q ?? "", answer: c?.answer ?? "", type: c?.type ?? "custom", split: c?.split ?? "test", conflict: c?.conflict ?? false, evidence: (c?.evidence ?? []).map((e: Any) => [e.doc, ...e.contains].join(" | ")).join("\n") })
  const save = async () => {
    const evidence = edit.evidence.split("\n").map((l: string) => l.split("|").map((x) => x.trim()).filter(Boolean)).filter((l: string[]) => l.length > 1).map(([doc, ...contains]: string[]) => ({ doc, contains }))
    await api(`/datasets/${d.id}/cases${edit.id ? `/${edit.id}` : ""}`, { method: edit.id ? "PUT" : "POST", json: { q: edit.q, answer: edit.answer || null, type: edit.type || "custom", split: edit.split, conflict: edit.conflict, evidence } })
    setEdit(null); toast.success("Question saved."); await cs.reload(); changed()
  }
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2"><Button onClick={() => open()}><PlusIcon />Add question</Button><Button variant="outline" onClick={() => setMake(true)}>New question set</Button>{d.id !== "benchmark" && <Confirm title={`Delete ${d.name}?`} text="Its questions and results are removed for good." action="Delete" run={async () => { await api(`/datasets/${d.id}`, { method: "DELETE" }); changed() }}>Delete set</Confirm>}</div>
      {cs.data.length ? <Table><TableHeader><TableRow><TableHead>Question</TableHead><TableHead>Expected</TableHead><TableHead>Type</TableHead><TableHead>Split</TableHead><TableHead /></TableRow></TableHeader><TableBody>{cs.data.map((c) => <TableRow key={c.id}><TableCell className="min-w-64 whitespace-normal">{c.q}</TableCell><TableCell className="whitespace-normal">{c.evidence.length ? c.answer || "–" : <span className="text-muted-foreground">should refuse</span>}</TableCell><TableCell>{c.type}</TableCell><TableCell>{c.split}</TableCell><TableCell className="text-right"><Button variant="ghost" size="sm" onClick={() => open(c)}>Edit</Button><Confirm title="Delete this question?" text="This cannot be undone." action="Delete" run={async () => { await api(`/datasets/${d.id}/cases/${c.id}`, { method: "DELETE" }); await cs.reload() }}>Delete</Confirm></TableCell></TableRow>)}</TableBody></Table> : <p className="text-sm text-muted-foreground">No questions yet.</p>}
      <Dialog open={!!edit} onOpenChange={(o) => !o && setEdit(null)}><DialogContent>{edit && <><DialogHeader><DialogTitle>{edit.id ? "Edit question" : "Add question"}</DialogTitle></DialogHeader>
        <FieldGroup><Field><FieldLabel htmlFor="q">Question</FieldLabel><Textarea id="q" value={edit.q} onChange={(e) => setEdit({ ...edit, q: e.target.value })} /></Field><Field><FieldLabel htmlFor="ans">The answer must contain</FieldLabel><Input id="ans" value={edit.answer} onChange={(e) => setEdit({ ...edit, answer: e.target.value })} /></Field>
          <Field><FieldLabel htmlFor="ev">Evidence</FieldLabel><Textarea id="ev" rows={3} placeholder="Document title | text it must contain" value={edit.evidence} onChange={(e) => setEdit({ ...edit, evidence: e.target.value })} /><FieldDescription>One passage per line. Leave empty if the documents cannot answer it.</FieldDescription></Field>
          <div className="flex flex-wrap items-center gap-3"><Pick label="Split" value={edit.split} onChange={(v) => setEdit({ ...edit, split: v })} items={SPLIT.slice(1)} /><Label className="font-normal"><Checkbox checked={edit.conflict} onCheckedChange={(c) => setEdit({ ...edit, conflict: !!c })} />The sources disagree</Label></div></FieldGroup>
        <DialogFooter><Button variant="outline" onClick={() => setEdit(null)}>Cancel</Button><Act run={save} disabled={edit.q.trim().length < 2}>Save question</Act></DialogFooter></>}</DialogContent></Dialog>
      <Dialog open={make} onOpenChange={setMake}><DialogContent><DialogHeader><DialogTitle>New question set</DialogTitle></DialogHeader><FieldGroup><Field><FieldLabel htmlFor="nm">Name</FieldLabel><Input id="nm" value={name} onChange={(e) => setName(e.target.value)} /></Field><Field><FieldLabel htmlFor="col">Documents to search</FieldLabel><Pick id="col" value={col} onChange={setCol} items={[...new Set(["default", ...(opt.data?.collections ?? [])])].map((c): [string, string] => [c, collectionName(c)])} /></Field></FieldGroup><DialogFooter><Act disabled={!name.trim()} run={async () => { await api("/datasets", { json: { name: name.trim(), collection: col } }); setMake(false); setName(""); changed(); toast.success("Question set created. Choose it in the list.") }}>Create</Act></DialogFooter></DialogContent></Dialog>
    </div>
  )
}

function Run({ id }: { id: string }) {
  const { data: r, error, reload } = useLoad(`/runs/${id}`)
  const [only, setOnly] = useState("all")
  if (error) return <Problem text={error} retry={reload} />
  if (!r) return <Loading rows={5} />
  const bad = (x: Any) => (x.recall != null && x.complete < 1) || x.correct === false || x.abstained_right === false
  const rows = r.rows.filter((x: Any) => only === "all" || bad(x))
  return (
    <div className="space-y-4 text-sm">
      <div className="flex flex-wrap items-center gap-3"><Button variant="ghost" size="sm" nativeButton={false} render={<a href="#advanced/evaluation" />}>All runs</Button><h1 className="text-lg font-semibold">{r.name}</h1><Pick label="Show" value={only} onChange={setOnly} items={[["all", "All questions"], ["bad", "Problems only"]]} /></div>
      <p className="text-muted-foreground">{r.dataset_name}, {plural(r.questions, "question")} ({r.split.join(", ")}), {r.chunks} passages, {when(r.at)}</p>
      <Table><TableHeader><TableRow><TableHead>Question</TableHead><TableHead>Evidence found</TableHead><TableHead>Answer</TableHead><TableHead>Expected</TableHead><TableHead className={num}>Confidence</TableHead><TableHead /></TableRow></TableHeader>
        <TableBody>{rows.map((x: Any) => { const ok = x.recall == null ? !x.answered : x.correct; return <TableRow key={x.id}><TableCell className="min-w-64 whitespace-normal">{x.q}</TableCell><TableCell className={x.recall != null && !x.complete ? "text-destructive" : "text-muted-foreground"}>{x.recall == null ? "none exists" : pct(x.recall)}</TableCell><TableCell className={`max-w-64 whitespace-normal ${x.answered == null ? "" : ok ? "text-emerald-700 dark:text-emerald-400" : "text-destructive"}`}>{x.answered == null ? "–" : x.answered ? x.answer : "Refused"}</TableCell><TableCell className="whitespace-normal">{x.recall == null ? "Refusal" : x.expected || "–"}</TableCell><TableCell className={num}>{pct(x.confidence)}</TableCell><TableCell><a className="underline underline-offset-2" href={`#advanced/debugger/${x.trace_id}`}>Inspect</a></TableCell></TableRow> })}</TableBody></Table>
    </div>
  )
}
