import { CheckCircle2Icon } from "lucide-react"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { Act, Loading, Page, Pick, Problem } from "@/components/common"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { api, useLoad, type Any } from "@/lib/api"

export function Model({ onSaved }: { onSaved: () => void }) {
  const cur = useLoad("/model")
  const [f, setF] = useState({ provider: "", model: "", base_url: "", key: "" })
  const [models, setModels] = useState<string[] | null>(null)
  const [state, setState] = useState<{ ok?: string; bad?: string; busy?: boolean }>({})
  useEffect(() => { if (cur.data) setF({ provider: cur.data.provider, model: cur.data.model, base_url: cur.data.base_url, key: "" }) }, [cur.data])
  const p = cur.data?.providers.find((x: Any) => x.id === f.provider)
  const ready = p && (p.local || (p.custom ? /^https?:\/\/.+/.test(f.base_url) : p.has_key || f.key.trim().length > 7))
  // fetch the model list as soon as there is enough to ask with
  useEffect(() => {
    setModels(null); setState({})
    if (!ready) return
    let stop = false
    const t = setTimeout(async () => {
      setState({ busy: true })
      try { const r = await api("/model/list", { json: { provider: f.provider, base_url: f.base_url, key: f.key || null } }); if (!stop) { setModels(r.models); setState({}); if (r.models.length === 1) setF((x) => ({ ...x, model: x.model || r.models[0] })) } }
      catch (e) { if (!stop) setState({ bad: (e as Error).message }) }
    }, 600)
    return () => { stop = true; clearTimeout(t) }
  }, [f.provider, f.base_url, f.key, ready])
  if (cur.error) return <Page title="Model"><Problem text={cur.error} retry={cur.reload} /></Page>
  if (!cur.data) return <Page title="Model"><Loading /></Page>
  const save = async () => {
    await api("/model", { method: "PUT", json: { ...f, key: f.key || null } })
    await cur.reload(); onSaved()
    if (!f.provider) return void toast.success("Saved. Questions now show the passages that fit best.")
    try { await api("/model/test", { json: {} }); setState({ ok: `${f.model} answered. It is now used for your questions.` }) }
    catch (e) { setState({ bad: `Saved, but the test failed. ${(e as Error).message}` }) }
  }
  return (
    <Page title="Model" text="A language model reads the best passages and writes the answer. Without one, you see the passages themselves.">
      <FieldGroup>
        <Field><FieldLabel htmlFor="provider">Provider</FieldLabel>
          <Pick id="provider" value={f.provider} onChange={(v) => setF({ provider: v, model: "", base_url: "", key: "" })} items={[["", "No model, only passages"], ...cur.data.providers.map((x: Any): [string, string] => [x.id, x.name + (x.local ? " (on this computer)" : "")])]} />
          {p && !p.local && <FieldDescription>Your question and the passages found are sent to {p.custom ? "this endpoint" : p.name}. Nothing else leaves this computer.</FieldDescription>}</Field>
        {p?.custom && <Field><FieldLabel htmlFor="url">Address</FieldLabel><Input id="url" type="url" placeholder="https://example.com/v1" value={f.base_url} onChange={(e) => setF({ ...f, base_url: e.target.value.trim() })} /></Field>}
        {p && !p.local && <Field><FieldLabel htmlFor="key">API key</FieldLabel><Input id="key" type="password" autoComplete="off" placeholder={p.has_key ? "A key is saved. Type to replace it." : p.custom ? "Leave empty if none is needed" : "Paste your key"} value={f.key} onChange={(e) => setF({ ...f, key: e.target.value })} />
          <FieldDescription>Kept in this computer's credential store and never shown again.{p.keys && <> <a href={p.keys} target="_blank" rel="noreferrer">Get a key</a></>}</FieldDescription></Field>}
        {p && <Field><FieldLabel htmlFor="model">Model</FieldLabel>
          {models?.length ? <Pick id="model" value={f.model} onChange={(v) => setF({ ...f, model: v })} items={[...(f.model && !models.includes(f.model) ? [[f.model, f.model] as [string, string]] : f.model ? [] : [["", "Choose a model"] as [string, string]]), ...models.map((m): [string, string] => [m, m])]} />
            : <Input id="model" placeholder="Model name" value={f.model} onChange={(e) => setF({ ...f, model: e.target.value })} />}
          {state.busy && <FieldDescription className="flex items-center gap-2"><Spinner />Loading the models</FieldDescription>}{models?.length === 0 && <FieldDescription>The provider lists no models. Type the name.</FieldDescription>}</Field>}
        {state.bad && <Problem text={state.bad} />}
        {state.ok && <Alert><CheckCircle2Icon /><AlertTitle>Connected</AlertTitle><AlertDescription>{state.ok}</AlertDescription></Alert>}
        <div className="flex flex-wrap gap-2">
          <Act run={save} disabled={Boolean(f.provider) && !f.model.trim()}>{f.provider ? "Save and test" : "Save"}</Act>
          {p?.has_key && !p.local && <Act variant="ghost" run={async () => { await api("/model", { method: "PUT", json: { provider: f.provider, model: f.model || cur.data.model || "-", base_url: f.base_url, key: "" } }); await api("/model", { method: "PUT", json: { provider: "" } }); await cur.reload(); onSaved(); toast.success("Key removed. Questions now show the passages that fit best.") }}>Remove key</Act>}
        </div>
      </FieldGroup>
    </Page>
  )
}
