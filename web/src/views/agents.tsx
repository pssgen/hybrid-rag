import { ArrowLeftIcon, CopyIcon, PencilIcon, PlusIcon, Trash2Icon } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { Act, Confirm, Loading, Page, Pick, Problem } from "@/components/common"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Item, ItemActions, ItemContent, ItemDescription, ItemGroup, ItemTitle } from "@/components/ui/item"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { api, collectionName, plural, useLoad, type Any } from "@/lib/api"

const EMPTY = { id: "", name: "", prompt: "", collections: [] as string[], documents: [] as string[] }

export function Agents({ use }: { use: (id: string) => void }) {
  const list = useLoad<Any[]>("/agents"), docs = useLoad<Any[]>("/documents"), model = useLoad("/model")
  const [edit, setEdit] = useState<typeof EMPTY | null>(null)
  const back = <Button variant="ghost" size="sm" nativeButton={false} render={<a href="#ask" />}><ArrowLeftIcon />Chat</Button>
  if (list.error) return <Page title="Agents" actions={back}><Problem text={list.error} retry={list.reload} /></Page>
  if (!list.data) return <Page title="Agents" actions={back}><Loading /></Page>
  const scope = (a: Any) => [a.collections.map(collectionName).join(", "), a.documents.length ? plural(a.documents.length, "document") : ""].filter(Boolean).join(" and ") || "All documents"
  const copy = async (a: Any) => { await api("/agents", { json: { name: `${a.name} copy`.slice(0, 60), prompt: a.prompt, collections: a.collections, documents: a.documents } }); await list.reload(); toast.success("Agent copied.") }
  return (
    <Page title="Agents" text="An agent has its own tone, role and documents. Every agent answers only from your documents and shows its sources." actions={<>{back}<Button onClick={() => setEdit({ ...EMPTY })}><PlusIcon />New agent</Button></>}>
      <ItemGroup className="gap-0 divide-y rounded-xl border">
        {list.data.map((a) => (
          <Item key={a.id} role="listitem" className="rounded-none border-0">
            <ItemContent className="min-w-0"><ItemTitle className="max-w-full"><button className="truncate rounded underline-offset-4 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring" onClick={() => use(a.id)}>{a.name}</button>{a.builtin && <Badge variant="secondary">Standard</Badge>}</ItemTitle>
              <ItemDescription className="line-clamp-2">{a.prompt || "Answers plainly and briefly."}</ItemDescription><p className="text-xs text-muted-foreground">{scope(a)}</p></ItemContent>
            <ItemActions className="gap-1">
              <Button size="sm" variant="outline" onClick={() => use(a.id)}>Chat</Button>
              {!a.builtin && <Button size="icon-sm" variant="ghost" aria-label={`Edit ${a.name}`} title="Edit" onClick={() => setEdit({ id: a.id, name: a.name, prompt: a.prompt, collections: a.collections, documents: a.documents })}><PencilIcon /></Button>}
              <Act size="icon-sm" variant="ghost" aria-label={`Copy ${a.name}`} title="Copy" run={() => copy(a)}><CopyIcon /></Act>
              {!a.builtin && <Confirm size="icon-sm" aria-label={`Delete ${a.name}`} title={`Delete ${a.name}?`} text="Chats with this agent continue with the standard agent." action="Delete" run={async () => { await api(`/agents/${a.id}`, { method: "DELETE" }); await list.reload() }}><Trash2Icon /></Confirm>}
            </ItemActions>
          </Item>
        ))}
      </ItemGroup>
      <Dialog open={!!edit} onOpenChange={(o) => !o && setEdit(null)}>
        <DialogContent className="max-h-[92dvh] overflow-y-auto">{edit && <Editor a={edit} set={setEdit} docs={docs.data ?? []} noModel={model.data && !model.data.provider} done={async () => { setEdit(null); await list.reload(); toast.success("Agent saved.") }} />}</DialogContent>
      </Dialog>
    </Page>
  )
}

function Editor({ a, set, docs, noModel, done }: { a: typeof EMPTY; set: (a: typeof EMPTY) => void; docs: Any[]; noModel: boolean; done: () => Promise<void> }) {
  const [limit, setLimit] = useState(a.collections.length + a.documents.length > 0 ? "some" : "all")
  const cols = [...new Set([...docs.map((d) => d.collection as string), ...a.collections])], toggle = (xs: string[], x: string, on: unknown) => (on ? [...xs, x] : xs.filter((y) => y !== x))
  const none = limit === "some" && !a.collections.length && !a.documents.length
  const save = async () => { await api(`/agents${a.id ? `/${a.id}` : ""}`, { method: a.id ? "PUT" : "POST", json: { name: a.name, prompt: a.prompt, collections: limit === "all" ? [] : a.collections, documents: limit === "all" ? [] : a.documents } }); await done() }
  return (
    <>
      <DialogHeader><DialogTitle>{a.id ? "Edit agent" : "New agent"}</DialogTitle></DialogHeader>
      <FieldGroup>
        <Field><FieldLabel htmlFor="an">Name</FieldLabel><Input id="an" maxLength={60} placeholder="Contract helper" value={a.name} onChange={(e) => set({ ...a, name: e.target.value })} /></Field>
        <Field><FieldLabel htmlFor="ap">System prompt</FieldLabel><Textarea id="ap" rows={6} maxLength={4000} className="max-h-64" placeholder="You help the legal team. Be formal and brief. Answer in German." value={a.prompt} onChange={(e) => set({ ...a, prompt: e.target.value })} />
          <FieldDescription>Sets tone, role, language and format. Facts always come from your documents.{noModel && <> It takes effect once you <a href="#model">connect a model</a>.</>}</FieldDescription></Field>
        <Field><FieldLabel htmlFor="ad">Documents</FieldLabel><Pick id="ad" value={limit} onChange={setLimit} items={[["all", "All documents"], ["some", "Only these"]]} />
          {limit === "some" && <div className="max-h-52 space-y-2.5 overflow-y-auto rounded-lg border p-3">
            {cols.map((c) => <Label key={c} className="font-normal"><Checkbox checked={a.collections.includes(c)} onCheckedChange={(on) => set({ ...a, collections: toggle(a.collections, c, on) })} />Everything in {collectionName(c)}</Label>)}
            {docs.filter((d) => !a.collections.includes(d.collection)).map((d) => <Label key={d.id} className="min-w-0 font-normal"><Checkbox checked={a.documents.includes(d.id)} onCheckedChange={(on) => set({ ...a, documents: toggle(a.documents, d.id, on) })} /><span className="truncate">{d.title}</span></Label>)}
            {!docs.length && <p className="text-sm text-muted-foreground">No documents yet.</p>}</div>}</Field>
      </FieldGroup>
      <DialogFooter><Act run={save} disabled={!a.name.trim() || none}>Save agent</Act></DialogFooter>
    </>
  )
}
