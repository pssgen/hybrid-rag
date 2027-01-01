import { h, api, act, toast, head, field, select, check, table, follow, plural } from "./lib.js";
import { confirmButton } from "./documents.js";

const USES = { size: "all", overlap: ["structure", "fixed", "recursive", "token", "sentence", "paragraph", "markdown", "page", "table", "code"], parent_size: ["parent_child", "hierarchical"], window: ["sliding"], stride: ["sliding"], semantic_percentile: ["semantic"], separators: ["recursive"] };
const SKIP_SIZE = ["sliding"];

export async function show(box) {
  const [opt, { settings: s }, profiles, docs] = await Promise.all([api("/options"), api("/settings"), api("/profiles"), api("/documents")]);
  const c = s.chunking, r = s.retrieval, num = (o, k, min, max, step = 1) => h("input", { type: "number", min, max, step, value: o[k], oninput: e => o[k] = e.target.valueAsNumber });
  const show_ = x => JSON.stringify(x).slice(1, -1), parse = x => { try { return JSON.parse(`"${x.replace(/"/g, '\\"')}"`); } catch { return x; } };
  const params = h("div", { class: "fields" }), about = h("p", { class: "mute" }), preview = h("div");
  const drawParams = () => {
    const st = c.strategy, use = k => USES[k] === "all" ? !SKIP_SIZE.includes(st) : USES[k].includes(st), unit = ["fixed", "recursive"].includes(st) ? "characters" : "tokens";
    about.textContent = opt.strategies[st];
    params.replaceChildren(...[use("size") && field(`Chunk size (${unit})`, num(c, "size", 20, 2000)), use("overlap") && field(`Overlap (${unit})`, num(c, "overlap", 0, 500)), use("parent_size") && field("Parent size (tokens)", num(c, "parent_size", 50, 2000)), use("window") && field("Sentences per window", num(c, "window", 1, 20)), use("stride") && field("Step (sentences)", num(c, "stride", 1, 20)),
      use("semantic_percentile") && field("Split at the top percentile", num(c, "semantic_percentile", 50, 99)), use("separators") && field("Separators, largest first", h("input", { value: c.separators.map(show_).join(" | "), style: "width:190px", onchange: e => c.separators = e.target.value.split(/ ?\| ?/).map(parse).filter(Boolean) }))].filter(Boolean));
  };
  drawParams();
  const pick = h("select", { "aria-label": "Document to preview" }, docs.map(d => h("option", { value: d.id }, d.title)));
  const doPreview = act(async () => {
    const p = await api("/chunk-preview", { json: { document: pick.value, chunking: c } });
    preview.replaceChildren(h("p", {}, `${plural(p.indexed, "searchable passage")}${p.count > p.indexed ? ` and ${p.count - p.indexed} parents` : ""}. Tokens per passage: ${p.tokens.min} to ${p.tokens.max}, median ${p.tokens.median}.`),
      table(["Section", "Text", ["Page"], ["Tokens"]], p.chunks.slice(0, 20).map(x => h("tr", {}, h("td", { class: "small" }, x.section, !x.indexed && h("div", { class: "mute" }, "parent, context only"), x.level > 0 && h("div", { class: "mute" }, `level ${x.level}`)), h("td", { class: "small", style: "white-space:pre-wrap;overflow-wrap:anywhere" }, x.text.length > 320 ? x.text.slice(0, 320) + "…" : x.text), h("td", { class: "num" }, x.page ?? "–"), h("td", { class: "num" }, x.tokens)))));
  });
  const status = h("span", { class: "mute small", role: "status" });
  const save = act(async () => {
    const out = await api("/settings", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(s) });
    if (out.job) { await follow(out.job, j => status.textContent = j.stage); status.textContent = ""; }
    toast("Saved. New questions use this setup."); show(box);
  });
  const labels = { vector: "Vector (meaning)", bm25: "BM25 (keywords)", exact: "Literal (codes and names)", graph: "Graph (linked names)" };
  const weights = { ...Object.fromEntries(opt.methods.map(m => [m, 1])), ...r.weights }; r.weights = weights;
  box.replaceChildren(head("Retrieval", h("span", { class: "sp" }), status, h("button", { class: "primary", onclick: save }, "Save")),
    h("div", { class: "panel" }, h("h2", {}, "Chunking"), h("div", { class: "fields" }, field("Strategy", select(Object.keys(opt.strategies).map(k => [k, k.replace("_", "-")]), c.strategy, { onchange: e => { c.strategy = e.target.value; drawParams(); } })), field("Embedding model", select(opt.embed_models, c.embed_model, { onchange: e => c.embed_model = e.target.value })), check("Embed with document title and section", c.contextual, { onchange: e => c.contextual = e.target.checked })), h("div", { style: "margin:10px 0" }, about), params,
      docs.length ? h("div", { class: "section" }, h("div", { class: "row" }, pick, h("button", { onclick: doPreview }, "Preview chunks")), preview) : ""),
    h("div", { class: "panel section" }, h("h2", {}, "Search"), table(["Method", ["Weight"]], opt.methods.map(m => h("tr", {}, h("td", {}, check(labels[m], r.methods.includes(m), { onchange: e => r.methods = opt.methods.filter(x => x === m ? e.target.checked : r.methods.includes(x)) })), h("td", { class: "num" }, num(weights, m, 0, 5, .1)))), { style: "max-width:420px" }),
      h("div", { class: "fields", style: "margin-top:14px" }, field("Reranking", select([["blend", "Cross-encoder blended with search rank"], ["cross-encoder", "Cross-encoder only"], ["none", "None"]], r.reranker, { onchange: e => r.reranker = e.target.value })), field("Reranking model", select(opt.rerank_models, r.rerank_model, { onchange: e => r.rerank_model = e.target.value })), field("Passages per answer", num(r, "top_k", 1, 50)), field("Context limit (tokens)", num(r, "context_tokens", 100, 12000))),
      h("details", { style: "margin-top:16px" }, h("summary", {}, "Advanced"), h("div", { class: "fields" }, field("Candidates per method", num(r, "depth", 1, 200)), field("Candidates to rerank", num(r, "rerank_pool", 1, 100)), field("Fusion", select([["rrf", "Reciprocal rank fusion"], ["weighted", "Weighted scores"]], r.fusion, { onchange: e => r.fusion = e.target.value })), field("RRF constant", num(r, "rrf_k", 1, 500)), field("Duplicate threshold", num(r, "dedup", .3, 1, .05)), field("Diversity (MMR)", num(r, "mmr", 0, 1, .05))),
        h("div", { class: "stack", style: "margin-top:14px" }, [["decompose", "Split compound questions"], ["multi_hop", "Follow chains across documents"], ["adaptive", "Search again when evidence is thin"], ["llm_rewrite", "Rephrase with the local LLM (slow on CPU)"]].map(([k, t]) => h("div", {}, check(t, r[k], { onchange: e => r[k] = e.target.checked })))))),
    h("div", { class: "section" }, h("h2", {}, "Stored indexes"), h("p", { class: "mute" }, "Each chunking setup keeps its own index, so you can switch or compare without starting over."),
      table(["Setup", "Embedding model", ["Documents"], ["Passages"], ""], profiles.map(p => h("tr", {}, h("td", {}, `${p.strategy.replace("_", "-")}, size ${p.config.size}`, p.active && h("span", { class: "ok" }, " in use")), h("td", {}, p.embed_model), h("td", { class: "num" }, p.documents), h("td", { class: "num" }, p.chunks), h("td", { class: "num" }, !p.active && confirmButton("Delete", async () => { await api("/profiles/" + p.id, { method: "DELETE" }); show(box); })))))));
}
