import { h, api, act, toast, head, field, select, check, table, pct, ms, follow, empty, when, plural } from "./lib.js";
import { confirmButton } from "./documents.js";

const M = [["recall", "Recall@5"], ["precision", "Precision@5"], ["mrr", "MRR"], ["ndcg", "NDCG@5"], ["map", "MAP"], ["multi_hop_coverage", "Multi-hop coverage"], ["context_precision", "Context precision"], ["context_recall", "Context recall"], ["context_tokens", "Context tokens", x => x == null ? "–" : Math.round(x), -1], ["retrieval_ms", "Search time", ms, -1],
  ["correct", "Correct answers"], ["answer_precision", "Right when it answers"], ["faithfulness", "Faithfulness"], ["citation_accuracy", "Citation accuracy"], ["relevancy", "Answer relevancy"], ["abstention_accuracy", "Abstention accuracy"], ["refused_unanswerable", "Unanswerable refused"], ["wrongly_refused", "Wrongly refused", null, -1], ["conflicts_found", "Conflicts found"], ["answer_ms", "Answer time", ms, -1]];
let ds = null, sel = new Set(), tab = "compare";

export async function show(box, runId) {
  if (runId) return detail(box, runId);
  const [sets, opt] = await Promise.all([api("/datasets"), api("/options")]);
  if (!sets.length) return box.replaceChildren(head("Evaluation"), h("div", { class: "panel stack" }, h("p", {}, "Load the benchmark: invented documents with known answers, including tables, scans, contradictions and questions that cannot be answered."), h("button", { class: "primary", onclick: act(async () => { const r = await api("/sample", { json: {} }); toast("Indexing the sample documents."); for (const j of r.jobs) await follow(j); show(box); }) }, "Load benchmark")));
  ds = sets.some(s => s.id === ds) ? ds : sets[0].id;
  const body = h("div"), T = { compare: "Compare", run: "New experiment", questions: "Questions" };
  const seg = h("div", { class: "seg" }, Object.entries(T).map(([k, t]) => h("button", { "aria-pressed": String(tab === k), onclick: () => { tab = k; show(box); } }, t)));
  box.replaceChildren(head("Evaluation", h("span", { class: "sp" }), select(sets.map(s => [s.id, `${s.name} (${s.cases})`]), ds, { "aria-label": "Dataset", onchange: e => { ds = e.target.value; sel.clear(); show(box); } }), seg), body);
  await ({ compare, run, questions })[tab](body, sets.find(s => s.id === ds), opt, () => show(box));
}

async function compare(box, d, opt, again) {
  const runs = await api("/runs?dataset=" + ds);
  if (!runs.length) return box.replaceChildren(empty("No experiments yet. Start one under New experiment."));
  for (const s of [...sel]) if (!runs.some(r => r.id === s)) sel.delete(s);
  if (!sel.size) runs.slice(0, 5).forEach(r => sel.add(r.id));
  const out = h("div"), draw = () => {
    const rs = runs.filter(r => sel.has(r.id)).reverse();
    if (!rs.length) return out.replaceChildren(empty("Select runs below to compare them."));
    const mixed = new Set(rs.map(r => r.split + "/" + r.questions)).size > 1;
    out.replaceChildren(mixed ? h("p", { class: "note" }, "These runs used different sets of questions, so their numbers are not directly comparable.") : "", table(["Metric", ...rs.map(r => [r.name])], M.filter(([k]) => rs.some(r => r.metrics[k] != null)).map(([k, t, f, dir = 1]) => { const vs = rs.map(r => r.metrics[k]), ok = vs.filter(v => v != null), best = dir > 0 ? Math.max(...ok) : Math.min(...ok); return h("tr", {}, h("td", {}, t), vs.map(v => h("td", { class: "num" + (v != null && rs.length > 1 && v === best && new Set(ok).size > 1 && !mixed ? " best" : "") }, f ? f(v) : pct(v, 1)))); })));
  };
  draw();
  box.replaceChildren(out, h("div", { class: "section" }, h("h2", {}, "All runs"), table(["", "Setup", "Chunking", "Answers", "Questions", "Date", ""], runs.map(r => h("tr", {}, h("td", {}, h("input", { type: "checkbox", checked: sel.has(r.id), "aria-label": "Compare " + r.name, onchange: e => { e.target.checked ? sel.add(r.id) : sel.delete(r.id); draw(); } })), h("td", {}, h("a", { href: "#evaluation/" + r.id }, r.name)), h("td", {}, `${r.chunking.strategy.replace("_", "-")}, ${r.chunks} passages`), h("td", {}, r.provider || "not tested"), h("td", {}, `${r.questions} (${r.split.join(", ")})`), h("td", {}, when(r.at)), h("td", { class: "num" }, confirmButton("Delete", async () => { await api("/runs/" + r.id, { method: "DELETE" }); again(); })))))));
}

async function run(box, d, opt, again) {
  const picks = { preset: new Set(["Vector only", "BM25 only", "Graph only", "Hybrid", "Hybrid + cross-encoder", "Full pipeline"]), strategy: new Set(), embed: new Set(), rerank: new Set(), depth: new Set() };
  const group = (key, items, label = x => x) => items.map(x => h("div", {}, check(label(x), picks[key].has(x), { onchange: e => { e.target.checked ? picks[key].add(x) : picks[key].delete(x); count(); } })));
  const split = select([["", "All questions"], ["test", "Test only"], ["dev", "Development only"], ["phase1", "First version's questions"]], ""), prov = select([["", "Retrieval only"], ["extractive", "Quote the sources"], ["ollama", "Local LLM (slow)"], ["claude", "Claude (sends passages to Anthropic)"]], "extractive");
  const variants = () => [...[...picks.preset].map(p => ({ name: p, preset: p })), ...[...picks.strategy].map(s => ({ name: `Chunking: ${s.replace("_", "-")}`, chunking: { strategy: s } })), ...[...picks.embed].map(m => ({ name: m.split("/")[1], chunking: { embed_model: m } })), ...[...picks.rerank].map(m => ({ name: m.split("/")[1], retrieval: { rerank_model: m } })), ...[...picks.depth].map(n => ({ name: `Depth ${n}`, retrieval: { depth: n } }))];
  const n = h("span", { class: "mute" }), status = h("p", { class: "mute", role: "status" }), count = () => { const v = variants().length; n.textContent = v > 20 ? "Choose at most 20 setups." : plural(v, "setup"); };
  count();
  box.replaceChildren(h("div", { class: "cols" }, h("div", {}, h("h2", {}, "Retrieval"), group("preset", opt.presets)), h("div", {}, h("h2", {}, "Chunking strategy"), group("strategy", Object.keys(opt.strategies), x => x.replace("_", "-"))), h("div", {}, h("h2", {}, "Embedding model"), group("embed", opt.embed_models, x => x.split("/")[1]), h("h2", { style: "margin-top:16px" }, "Reranker"), group("rerank", opt.rerank_models, x => x.split("/")[1]), h("h2", { style: "margin-top:16px" }, "Candidates per method"), group("depth", [10, 30, 60, 100]))),
    h("p", { class: "small mute", style: "margin-top:14px" }, "Chunking, model and depth setups use your saved retrieval settings and change only that one thing. A model used for the first time is downloaded."),
    h("div", { class: "row", style: "margin-top:10px;align-items:end" }, field("Questions", split), field("Answers", prov), h("button", { class: "primary", onclick: act(async () => { const r = await api("/evaluate", { json: { dataset: ds, variants: variants(), provider: prov.value || null, split: split.value ? [split.value] : null } }); const j = await follow(r.job, j => status.textContent = j.stage); sel = new Set(j.result.runs); tab = "compare"; if (location.hash.startsWith("#evaluation")) again(); }) }, "Run experiment"), n), status,
    h("div", { class: "section" }, h("h2", {}, "Confidence calibration"), h("p", { class: "mute" }, "Fits the confidence score to how often answers turn out right, using the questions outside the test split. It is kept only if it also improves the test split."), h("button", { onclick: act(async () => { const r = await api("/calibrate/" + ds, { json: {} }); const j = (await follow(r.job, j => status.textContent = j.stage)).result; status.textContent = `${j.kept ? "Kept" : "Not kept"}: error on ${j.tested_on} test answers ${j.brier_before} before, ${j.brier_after} after (Brier score, lower is better).`; }) }, "Calibrate")));
}

async function questions(box, d, opt, again) {
  const cs = await api(`/datasets/${ds}/cases`), form = h("div");
  const edit = c => {
    c = structuredClone(c || { q: "", answer: "", evidence: [], type: "custom", split: "test", conflict: false });
    const q = h("textarea", { rows: 2, value: c.q }), a = h("input", { value: c.answer || "", style: "width:260px" }), ev = h("textarea", { rows: 3, class: "mono", value: c.evidence.map(e => [e.doc, ...e.contains].join(" | ")).join("\n"), placeholder: "Document title | text the passage must contain | more text" }), t = h("input", { value: c.type, style: "width:130px" }), sp = select(["dev", "test", "phase1"], c.split), x = h("input", { type: "checkbox", checked: c.conflict });
    form.replaceChildren(h("div", { class: "panel stack", style: "margin-bottom:16px" }, field("Question", q), h("div", { class: "fields" }, field("Expected answer contains", a), field("Type", t), field("Split", sp), h("label", { class: "c" }, x, "Sources conflict")), field("Evidence, one passage per line. Leave empty if the documents cannot answer it.", ev), h("div", { class: "row" }, h("button", { class: "primary", onclick: act(async () => { const json = { q: q.value, answer: a.value || null, type: t.value || "custom", split: sp.value, conflict: x.checked, evidence: ev.value.split("\n").map(l => l.split("|").map(s => s.trim()).filter(Boolean)).filter(l => l.length > 1).map(([doc, ...contains]) => ({ doc, contains })) }; await api(`/datasets/${ds}/cases${c.id ? "/" + c.id : ""}`, { json, method: c.id ? "PUT" : "POST" }); toast("Question saved."); again(); }) }, "Save question"), h("button", { onclick: () => form.replaceChildren() }, "Cancel"))));
    q.focus(); form.scrollIntoView({ block: "nearest" });
  };
  const nm = h("input", { placeholder: "New dataset name", "aria-label": "New dataset name" }), co = select(opt.collections.length ? opt.collections : ["default"], "default", { "aria-label": "Collection to search" });
  box.replaceChildren(h("div", { class: "row", style: "margin-bottom:14px" }, h("button", { class: "primary", onclick: () => edit() }, "Add question"), h("span", { class: "grow" }), nm, co, h("button", { onclick: act(async () => { if (!nm.value.trim()) throw Error("Enter a name for the dataset."); ds = (await api("/datasets", { json: { name: nm.value.trim(), collection: co.value } })).id; again(); }) }, "Create dataset"), ds !== "benchmark" && confirmButton("Delete dataset", async () => { await api("/datasets/" + ds, { method: "DELETE" }); ds = null; again(); })), form,
    cs.length ? table(["Question", "Expected", "Type", "Split", ["Evidence"], ""], cs.map(c => h("tr", {}, h("td", {}, c.q), h("td", {}, c.evidence.length ? c.answer || "–" : h("span", { class: "mute" }, "should refuse")), h("td", {}, c.type), h("td", {}, c.split), h("td", { class: "num" }, c.evidence.length), h("td", { class: "num" }, h("span", { class: "row", style: "justify-content:end;flex-wrap:nowrap" }, h("button", { class: "link small", onclick: () => edit(c) }, "Edit"), confirmButton("Delete", async () => { await api(`/datasets/${ds}/cases/${c.id}`, { method: "DELETE" }); again(); })))))) : empty("No questions yet."));
}

async function detail(box, id) {
  const r = await api("/runs/" + id), out = h("div"), F = { all: "All", wrong: "Problems only" };
  const bad = x => (x.recall != null && x.complete < 1) || x.correct === false || x.abstained_right === false;
  const draw = f => out.replaceChildren(table(["Question", "Type", "Evidence found", "Answer", "Expected", ["Confidence"], ""], r.rows.filter(x => f === "all" || bad(x)).map(x => h("tr", {}, h("td", {}, x.q), h("td", {}, x.type), h("td", { class: x.recall == null ? "mute" : x.complete ? "ok" : "bad" }, x.recall == null ? "none exists" : pct(x.recall)), h("td", { class: x.answered == null ? "" : (x.recall == null ? !x.answered : x.correct) ? "ok" : "bad" }, x.answered == null ? "–" : x.answered ? x.answer : "Refused"), h("td", {}, x.recall == null ? "Refusal" : x.expected || "–"), h("td", { class: "num" }, pct(x.confidence)), h("td", {}, h("a", { href: "#debugger/" + x.trace_id }, "Inspect"))))));
  const seg = h("div", { class: "seg" }, Object.entries(F).map(([k, t], i) => h("button", { "aria-pressed": String(!i), onclick: e => { [...seg.children].forEach(b => b.setAttribute("aria-pressed", String(b === e.target))); draw(k); } }, t)));
  draw("all");
  box.replaceChildren(h("p", {}, h("a", { href: "#evaluation" }, "All experiments")), head(r.name, h("span", { class: "sp" }), seg), h("p", { class: "mute" }, `${r.dataset_name}, ${plural(r.questions, "question")} (${r.split.join(", ")}), ${r.chunks} passages, ${when(r.at)}`), r.labels_missing.length ? h("p", { class: "note" }, `The expected evidence of ${plural(r.labels_missing.length, "question")} is not in the extracted documents: ${r.labels_missing.join("; ")}`) : "", out, h("details", { class: "section" }, h("summary", {}, "Exact configuration"), h("pre", {}, JSON.stringify({ chunking: r.chunking, retrieval: r.config }, null, 1))));
}
