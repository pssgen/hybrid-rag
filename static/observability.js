import { h, api, act, head, table, ms, select, empty, when, jobLine, toast } from "./lib.js";
import { waterfall } from "./debugger.js";
let tab = "overview";

export async function show(box, id) {
  if (id) { const t = await api("/traces/" + id), logs = await api("/logs?trace_id=" + id); return box.replaceChildren(h("p", {}, h("a", { href: "#observability" }, "Observability")), head(t.title || t.kind, h("span", { class: "mute" }, `${t.kind.replaceAll("_", " ")}, ${ms(t.ms)}`), t.detail.queries && h("a", { href: "#debugger/" + id }, "Open in debugger")), t.error ? h("p", { class: "note err" }, t.error) : "", waterfall(t), h("div", { class: "section" }, h("h2", {}, "Logs"), logTable(logs.reverse()))); }
  const body = h("div"), T = { overview: "Overview", traces: "Traces", logs: "Logs", jobs: "Jobs" }, seg = h("div", { class: "seg" }, Object.entries(T).map(([k, t]) => h("button", { "aria-pressed": String(tab === k), onclick: () => { tab = k; show(box); } }, t)));
  box.replaceChildren(head("Observability", h("span", { class: "sp" }), seg, h("button", { onclick: () => show(box) }, "Refresh")), body);
  await ({ overview, traces, logs, jobs })[tab](body);
}

async function overview(box) {
  const m = await api("/metrics"), k = m.kinds.question;
  const all = Object.values(m.kinds), n = all.reduce((a, x) => a + x.count, 0), e = all.reduce((a, x) => a + x.errors, 0), stat = (t, v) => h("div", {}, h("b", {}, v), h("span", { class: "mute" }, t));
  if (!n) return box.replaceChildren(empty("Nothing recorded yet."));
  box.replaceChildren(h("div", { class: "stats" }, stat("operations", n), stat("failed", e), stat("median question", ms(k?.p50)), stat("slowest 5% of questions", ms(k?.p95)), stat("LLM tokens in", m.llm_tokens.input.toLocaleString()), stat("LLM tokens out", m.llm_tokens.output.toLocaleString())),
    h("div", { class: "section" }, h("h2", {}, "Pipeline stages"), h("p", { class: "mute" }, `From the last ${m.window} operations, slowest first.`), table(["Stage", "Component", ["Runs"], ["Errors"], ["Median"], ["95th percentile"]], m.stages.map(s => h("tr", {}, h("td", {}, s.name.replaceAll("_", " ")), h("td", { class: "mute" }, s.component), h("td", { class: "num" }, s.count), h("td", { class: "num " + (s.errors ? "bad" : "mute") }, s.errors), h("td", { class: "num" }, ms(s.p50)), h("td", { class: "num" }, ms(s.p95)))))));
}
async function traces(box) {
  const out = h("div"), kind = select([["", "All operations"], ["question", "Questions"], ["ingest", "Uploads"], ["evaluate", "Evaluations"], ["evaluation_question", "Evaluation questions"], ["reindex", "Indexing"]], ""), st = select([["", "Any result"], ["ok", "Succeeded"], ["error", "Failed"]], "");
  const draw = async () => { const q = new URLSearchParams(Object.entries({ kind: kind.value, status: st.value }).filter(x => x[1])), ts = await api("/traces?" + q); out.replaceChildren(ts.length ? table(["Operation", "Type", "Result", ["Duration"], "Started"], ts.map(t => h("tr", {}, h("td", {}, h("a", { href: "#observability/" + t.id }, t.title || t.kind), t.error && h("div", { class: "small bad" }, t.error)), h("td", { class: "mute" }, t.kind.replaceAll("_", " ")), h("td", { class: t.status === "ok" ? "ok" : "bad" }, t.status === "ok" ? "Succeeded" : "Failed"), h("td", { class: "num" }, ms(t.ms)), h("td", {}, when(t.started))))) : empty("No matching operations.")); };
  kind.onchange = st.onchange = draw;
  box.replaceChildren(h("div", { class: "row", style: "margin-bottom:12px" }, kind, st), out); await draw();
}
const logTable = ls => ls.length ? table(["Time", "Severity", "Component", "Event", "Details"], ls.map(l => { const { ts, severity, component, event, request_id, trace_id, span_id, ...x } = l; return h("tr", {}, h("td", { class: "mono" }, new Date(ts).toLocaleTimeString()), h("td", { class: severity === "ERROR" ? "bad" : severity === "WARNING" ? "warn" : "mute" }, severity), h("td", {}, component), h("td", {}, event.replaceAll("_", " ")), h("td", { class: "mono", style: "overflow-wrap:anywhere" }, Object.entries(x).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join(" "), trace_id && [" ", h("a", { href: "#observability/" + trace_id }, "trace")])); })) : empty("No matching log entries.");
async function logs(box) {
  const out = h("div"), lv = select([["", "All severities"], "INFO", "WARNING", "ERROR"], ""), co = h("input", { placeholder: "Component, e.g. retrieval", "aria-label": "Component" });
  const draw = act(async () => out.replaceChildren(logTable(await api("/logs?" + new URLSearchParams(Object.entries({ level: lv.value, component: co.value.trim() }).filter(x => x[1]))))));
  lv.onchange = co.onchange = () => draw(); box.replaceChildren(h("div", { class: "row", style: "margin-bottom:12px" }, lv, co, h("span", { class: "mute small" }, "Also written to logs/app.jsonl. Question and document text is left out.")), out); await draw();
}
async function jobs(box) {
  const js = await api("/jobs");
  box.replaceChildren(js.length ? h("div", { class: "stack" }, js.map(j => h("div", { class: "row" }, jobLine(j), h("span", { class: "small mute" }, when(j.created)), j.trace_id && h("a", { class: "small", href: "#observability/" + j.trace_id }, "Trace"), j.status === "failed" && h("button", { class: "link small", onclick: act(async () => { await api(`/jobs/${j.id}/retry`, { json: {} }); toast("Trying again."); jobs(box); }) }, "Try again")))) : empty("No jobs yet."));
}
