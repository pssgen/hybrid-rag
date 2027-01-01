import { useEffect, useState } from "react"
import { toast } from "sonner"
import { Act, Confirm, Loading, Pick, Problem } from "@/components/common"
import { Checkbox } from "@/components/ui/checkbox"
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { api, follow, useLoad, type Any } from "@/lib/api"

const METHOD: Record<string, string> = { vector: "By meaning", bm25: "By keywords", exact: "Names and codes", graph: "Linked names" }
const USES: Record<string, string[]> = { overlap: ["structure", "fixed", "recursive", "token", "sentence", "paragraph", "markdown", "page", "table", "code"], parent_size: ["parent_child", "hierarchical"], window: ["sliding"], stride: ["sliding"], semantic_percentile: ["semantic"] }

// Defined outside the page, so that inputs keep their focus while the page updates.
function N({ label, v, on, ...p }: { label: string; v: number; on: (x: number) => void } & Omit<React.ComponentProps<typeof Input>, "value" | "onChange">) {
  const id = label.replace(/\W/g, "")
  return <Field className="w-40"><FieldLabel htmlFor={id} className="text-xs">{label}</FieldLabel><Input id={id} type="number" defaultValue={v} onBlur={(e) => on(e.target.valueAsNumber)} {...p} /></Field>
}

export function Tuning() {
  const load = useLoad("/settings"), opt = useLoad("/options"), prof = useLoad<Any[]>("/profiles"), docs = useLoad<Any[]>("/documents")
  const [s, setS] = useState<Any | null>(null), [stage, setStage] = useState(""), [doc, setDoc] = useState(""), [pre, setPre] = useState<Any | null>(null)
  useEffect(() => { if (load.data) setS(structuredClone(load.data.settings)) }, [load.data])
  const err = load.error || opt.error
  if (err) return <Problem text={err} retry={() => { void load.reload(); void opt.reload() }} />
  if (!s || !opt.data) return <Loading rows={5} />
  const c = s.chunking, r = s.retrieval, o = opt.data
  const set = (p: Any) => setS({ ...s, ...p }), setC = (p: Any) => set({ chunking: { ...c, ...p } }), setR = (p: Any) => set({ retrieval: { ...r, ...p } })
  const save = async () => {
    const x = await api("/settings", { method: "PUT", json: s })
    if (x.job) await follow(x.job, (j) => setStage(j.stage))
    setStage(""); toast.success("Settings saved."); await Promise.all([load.reload(), prof.reload()])
  }
  const unit = ["fixed", "recursive"].includes(c.strategy) ? "characters" : "tokens"
  return (
    <div className="max-w-4xl space-y-8 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <Label className="items-start gap-3"><Switch checked={s.orchestrate} onCheckedChange={(v) => set({ orchestrate: v })} className="mt-0.5" /><span><span className="block font-medium">Choose the search automatically</span><span className="block max-w-prose font-normal text-muted-foreground">Picks methods for each question and searches again when the evidence is weak. Turn it off to use the fixed settings below for every question.</span></span></Label>
        <div className="flex items-center gap-3">{stage && <span role="status" className="text-muted-foreground">{stage}</span>}<Act run={save}>Save</Act></div>
      </div>
      <section className="space-y-4 border-t pt-5"><h2 className="font-semibold">Splitting documents</h2>
        <div className="flex flex-wrap items-end gap-4"><Field className="w-48"><FieldLabel htmlFor="st" className="text-xs">Method</FieldLabel><Pick id="st" value={c.strategy} onChange={(v) => { setC({ strategy: v }); setPre(null) }} items={Object.keys(o.strategies).map((k): [string, string] => [k, k === "auto" ? "automatic" : k.replace("_", "-")])} /></Field>
          <Field className="w-72"><FieldLabel htmlFor="em" className="text-xs">Embedding model</FieldLabel><Pick id="em" value={c.embed_model} onChange={(v) => setC({ embed_model: v })} items={o.embed_models.map((m: string): [string, string] => [m, m.split("/").at(-1)!])} /></Field>
          {c.strategy !== "sliding" && <N key={"size" + c.strategy} label={`Size (${unit})`} v={c.size} on={(x) => setC({ size: x })} min={20} max={2000} />}
          {(["overlap", "parent_size", "window", "stride", "semantic_percentile"] as const).filter((k) => USES[k].includes(c.strategy)).map((k) => <N key={k} label={{ overlap: `Overlap (${unit})`, parent_size: "Parent size (tokens)", window: "Sentences per window", stride: "Step in sentences", semantic_percentile: "Split percentile" }[k]} v={c[k]} on={(x) => setC({ [k]: x })} />)}</div>
        <FieldDescription>{o.strategies[c.strategy]}</FieldDescription>
        {!!docs.data?.length && <div className="flex flex-wrap items-center gap-2"><Pick label="Document" className="max-w-64" value={doc || docs.data[0].id} onChange={setDoc} items={docs.data.map((d): [string, string] => [d.id, d.title])} /><Act variant="outline" run={async () => setPre(await api("/chunk-preview", { json: { document: doc || docs.data![0].id, chunking: c } }))}>Preview</Act></div>}
        {pre && <div><p className="mb-2">{pre.indexed} passages of {pre.tokens.min} to {pre.tokens.max} tokens, median {pre.tokens.median}.</p><div className="max-h-96 overflow-auto rounded-lg border"><Table><TableHeader><TableRow><TableHead>Section</TableHead><TableHead>Text</TableHead><TableHead className="text-right">Tokens</TableHead></TableRow></TableHeader><TableBody>{pre.chunks.slice(0, 20).map((x: Any, i: number) => <TableRow key={i} className="align-top"><TableCell className="max-w-44 whitespace-normal">{x.section || "–"}{!x.indexed && <span className="block text-muted-foreground">context only</span>}</TableCell><TableCell className="min-w-72 whitespace-pre-wrap text-muted-foreground">{x.text.slice(0, 260)}{x.text.length > 260 && "…"}</TableCell><TableCell className="text-right tabular-nums">{x.tokens}</TableCell></TableRow>)}</TableBody></Table></div></div>}
      </section>
      <section className="space-y-4 border-t pt-5"><h2 className="font-semibold">Fixed search settings</h2>
        <div className="flex flex-wrap gap-x-8 gap-y-3">{o.methods.map((m: string) => <div key={m} className="flex items-center gap-2"><Label className="font-normal"><Checkbox checked={r.methods.includes(m)} onCheckedChange={(v) => setR({ methods: o.methods.filter((x: string) => (x === m ? v : r.methods.includes(x))) })} />{METHOD[m]}</Label><Input type="number" aria-label={`Weight of ${METHOD[m]}`} title="Weight" step={0.1} min={0} className="w-16" defaultValue={r.weights[m] ?? 1} onBlur={(e) => setR({ weights: { ...r.weights, [m]: e.target.valueAsNumber } })} /></div>)}</div>
        <div className="flex flex-wrap items-end gap-4"><Field className="w-64"><FieldLabel htmlFor="rr" className="text-xs">Reranking</FieldLabel><Pick id="rr" value={r.reranker} onChange={(v) => setR({ reranker: v })} items={[["blend", "Blended with search order"], ["cross-encoder", "Reranking model only"], ["none", "Off"]]} /></Field><Field className="w-64"><FieldLabel htmlFor="rm" className="text-xs">Reranking model</FieldLabel><Pick id="rm" value={r.rerank_model} onChange={(v) => setR({ rerank_model: v })} items={o.rerank_models.map((m: string): [string, string] => [m, m.split("/").at(-1)!])} /></Field>
          <N label="Passages per answer" v={r.top_k} on={(x) => setR({ top_k: x })} /><N label="Context limit (tokens)" v={r.context_tokens} on={(x) => setR({ context_tokens: x })} /><N label="Candidates per method" v={r.depth} on={(x) => setR({ depth: x })} /><N label="Candidates to rerank" v={r.rerank_pool} on={(x) => setR({ rerank_pool: x })} /><N label="Duplicate threshold" step={0.05} v={r.dedup} on={(x) => setR({ dedup: x })} /><N label="Diversity" step={0.05} v={r.mmr} on={(x) => setR({ mmr: x })} /></div>
        <div className="flex flex-wrap gap-x-8 gap-y-2">{([["decompose", "Split compound questions"], ["multi_hop", "Follow chains of facts"], ["adaptive", "Widen thin results"]] as const).map(([k, t]) => <Label key={k} className="font-normal"><Checkbox checked={r[k]} onCheckedChange={(v) => setR({ [k]: !!v })} />{t}</Label>)}</div>
      </section>
      <section className="space-y-4 border-t pt-5"><h2 className="font-semibold">Answers and reading</h2>
        <div className="flex flex-wrap items-end gap-4"><N label="Minimum confidence" step={0.05} v={s.min_confidence} on={(x) => set({ min_confidence: x })} /><N label="Support per statement" step={0.05} v={s.verify_entailment} on={(x) => set({ verify_entailment: x })} /><Field className="w-64"><FieldLabel htmlFor="ocr" className="text-xs">Text recognition in PDFs</FieldLabel><Pick id="ocr" value={s.ocr} onChange={(v) => set({ ocr: v })} items={[["auto", "When a page has no text"], ["always", "Every page"], ["off", "Off"]]} /></Field>
          <Field className="w-64"><FieldLabel htmlFor="vis" className="text-xs">Image description model (Ollama)</FieldLabel><Input id="vis" placeholder="Off" value={s.vision_model} onChange={(e) => set({ vision_model: e.target.value.trim() })} /></Field></div></section>
      <section className="border-t pt-5"><h2 className="mb-2 font-semibold">Stored indexes</h2>
        {prof.data ? <Table><TableHeader><TableRow><TableHead>Splitting</TableHead><TableHead>Embedding model</TableHead><TableHead className="text-right">Documents</TableHead><TableHead className="text-right">Passages</TableHead><TableHead /></TableRow></TableHeader><TableBody>{prof.data.map((p) => <TableRow key={p.id}><TableCell>{p.strategy.replace("_", "-")}, size {p.config.size}{p.active && <span className="text-muted-foreground"> (in use)</span>}</TableCell><TableCell>{p.embed_model.split("/").at(-1)}</TableCell><TableCell className="text-right tabular-nums">{p.documents}</TableCell><TableCell className="text-right tabular-nums">{p.chunks}</TableCell><TableCell className="text-right">{!p.active && <Confirm title="Delete this index?" text="The documents stay. The index is built again if you choose these settings later." action="Delete" run={async () => { await api(`/profiles/${p.id}`, { method: "DELETE" }); await prof.reload() }}>Delete</Confirm>}</TableCell></TableRow>)}</TableBody></Table> : <Loading rows={1} />}</section>
    </div>
  )
}
