import { h, api, head, table, ms, pct, select, empty, when, plural } from "./lib.js";

const NAMES = { vector: "Vector", bm25: "BM25", exact: "Literal", graph: "Graph" };

export async function show(box, id) {
  const list = (await api("/traces?limit=200")).filter(t => t.kind === "question" || t.id === id || t.kind === "evaluation_question").slice(0, 80);
  if (!list.length) return box.replaceChildren(head("Retrieval debugger"), empty("Ask a question first. Every step of its search will show up here."));
  id ||= (list.find(t => t.kind === "question") || list[0]).id;
  const main = h("div"), side = h("div", { class: "list", "aria-label": "Questions" }, list.map(t => h("button", { "aria-current": t.id === id ? "true" : null, onclick: () => location.hash = "debugger/" + t.id }, t.title, h("div", { class: "small mute" }, `${when(t.started)}, ${ms(t.ms)}${t.kind === "evaluation_question" ? ", evaluation" : ""}`))));
  box.replaceChildren(head("Retrieval debugger"), h("div", { class: "dbg" }, side, main));
  const t = await api("/traces/" + id), d = t.detail;
  if (!d.queries) return main.replaceChildren(h("h2", {}, t.title), h("p", { class: "note err" }, t.error || "This trace has no retrieval steps."), waterfall(t));
  const used = new Map(d.context.flatMap((c, i) => [[c.id, i + 1], [c.matched, i + 1]])), chunk = i => d.chunks[i] || d.context.find(c => c.id === i) || { title: i, heading: "", snippet: "" };
  const name = c => [c.title, c.heading?.split(" > ").at(-1)].filter(Boolean).join(", ");
  const stage = (n, title, note, ...kids) => h("section", { class: "stage" }, h("h2", {}, `${n}. ${title}`, h("small", {}, note)), kids);

  // 2. candidates, per query
  const cand = h("div"), drawCand = i => {
    const q = d.queries[i];
    cand.replaceChildren(h("div", { class: "cols" }, Object.entries(q.results).map(([m, hits]) => h("div", {}, h("h3", {}, NAMES[m], h("span", { class: "mute small", style: "font-weight:400" }, ` ${plural(hits.length, "hit")}`)), hits.slice(0, 8).map(x => h("div", { class: "hit" + (used.has(x.id) ? " used" : ""), title: chunk(x.id).snippet }, h("span", { class: "mute" }, x.rank), h("div", { class: "grow" }, h("div", { class: "clip" }, name(chunk(x.id))), x.paths && h("div", { class: "small mute clip", title: x.paths.join("; ") }, x.paths.join("; "))), h("span", { class: "num mute" }, x.score.toFixed(x.score < 10 ? 2 : 1)))), hits.length ? "" : empty("Nothing found")))));
  };
  drawCand(0);
  // 3. fusion and reranking, per round
  const rank = h("div"), drawRank = i => {
    const r = d.rounds[i], fused = Object.fromEntries(r.fused.map(f => [f.id, f])), ms_ = d.config.methods;
    rank.replaceChildren(h("p", { class: "small mute" }, `Judged against: “${r.question}”`), table([["New"], ["Before"], ["Change"], "Passage", ...ms_.map(m => [NAMES[m]]), ["Reranker score"]], r.reranked.slice(0, 14).map(x => { const up = x.was - x.rank; return h("tr", {}, h("td", { class: "num" }, x.rank), h("td", { class: "num mute" }, x.was), h("td", { class: "num " + (up > 0 ? "ok" : up < 0 ? "bad" : "mute") }, up > 0 ? "▲ " + up : up < 0 ? "▼ " + -up : "–"), h("td", { title: chunk(x.id).snippet }, name(chunk(x.id)), used.has(x.id) && h("span", { class: "ok small" }, ` source ${used.get(x.id)}`)), ms_.map(m => h("td", { class: "num mute" }, fused[x.id]?.ranks[m] ? "#" + fused[x.id].ranks[m] : "–")), h("td", { class: "num" }, x.score ?? "–")); })));
  };
  drawRank(d.rounds.length - 1);
  const a = d.answer, s = d.sufficiency, claims = a ? [...a.claims, ...a.rejected].filter(c => c.source) : [];
  const WORD = { source_exists: "source exists", quote_in_source: "quote found", numbers_match: "numbers match", entailed: "meaning supported", cells_match: "cells match", recalculated: "recalculated" };
  main.replaceChildren(
    h("div", { class: "row" }, h("h1", {}, d.original), h("span", { class: "mute" }, ms(t.ms))), a ? h("p", { style: "margin:8px 0 18px" }, h("strong", {}, a.answer), h("span", { class: "mute" }, ` ${pct(a.confidence)} confidence`), a.reason && h("span", { class: "mute" }, `. ${a.reason}`)) : "",
    stage(1, "Query", "how the question was understood", table(["Searched for", "Why", ["Weight"]], d.queries.map(q => h("tr", {}, h("td", {}, q.text), h("td", { class: "mute" }, q.kind), h("td", { class: "num" }, q.weight)))),
      d.hops.length ? h("div", { style: "margin-top:12px" }, d.hops.map(x => h("p", {}, `“${x.question}” `, x.answer ? [h("strong", {}, x.answer), h("span", { class: "mute" }, `, so the next question is “${x.next}”`)] : h("span", { class: "warn" }, "could not be answered, so the chain stopped here")))) : "", h("p", { class: "small mute", style: "margin-top:10px" }, d.entities.length ? "Known names in the question: " + d.entities.join(", ") : "No known names in the question, so graph search had no starting point.")),
    stage(2, "Candidates", "what each method found; marked rows became evidence", d.queries.length > 1 ? h("p", {}, select(d.queries.map((q, i) => [i, `${q.text} (${q.kind})`]), 0, { "aria-label": "Query", onchange: e => drawCand(+e.target.value), style: "max-width:100%" })) : "", cand),
    stage(3, "Fusion and reranking", "how the order changed", d.rounds.length > 1 ? h("p", {}, select(d.rounds.map((r, i) => [i, `Round ${i + 1}: ${r.reason}`]), d.rounds.length - 1, { "aria-label": "Round", onchange: e => drawRank(+e.target.value), style: "max-width:100%" })) : "", rank),
    stage(4, "Evidence", `${plural(d.context.length, "passage")}, ${d.context.reduce((x, c) => x + c.tokens, 0)} tokens passed to the answer step`, h("p", { class: s.sufficient ? "ok" : "warn" }, s.sufficient ? "Judged sufficient." : "Judged insufficient.", h("span", { class: "mute" }, ` Covers ${pct(s.coverage)} of the question's terms. Reader margin ${s.reader_margin}, best reranker score ${s.top_rerank}.${s.missing_identifiers.length ? " Not found anywhere: " + s.missing_identifiers.join(", ") + "." : ""}`)),
      d.context.map((c, i) => h("details", {}, h("summary", {}, `${i + 1}. ${name(c)}${c.page ? `, page ${c.page}` : ""} (${c.tokens} tokens)`), h("pre", { style: "padding:4px 0 12px 18px" }, c.text))), d.dropped.length ? h("p", { class: "small mute", style: "margin-top:10px" }, `Left out: ${d.dropped.slice(0, 8).map(x => `${x.title} (${x.duplicate_of ? "repeats another passage" : x.reason})`).join(", ")}${d.dropped.length > 8 ? ` and ${d.dropped.length - 8} more` : ""}`) : ""),
    a ? stage(5, "Claim verification", `answer written by: ${a.method === "table" ? "table calculation" : a.provider}`, claims.length ? table(["Result", "Claim", "Checks", ["Source"], ["Support"]], claims.map(c => h("tr", {}, h("td", { class: c.status === "verified" ? "ok" : "bad" }, c.status === "verified" ? "Passed" : c.status === "contradicted" ? "Contradicted" : "Failed"), h("td", {}, c.text, c.reason && h("div", { class: "small bad" }, c.reason), c.quote && c.quote !== c.text && h("div", { class: "small mute" }, `Quote: “${c.quote}”`)), h("td", { class: "small" }, Object.entries(c.checks).map(([k, v]) => h("div", { class: v ? "ok" : "bad" }, `${v ? "✓" : "✗"} ${WORD[k] || k}`))), h("td", { class: "num" }, c.source), h("td", { class: "num" }, pct(c.entailment))))) : empty(`No claim was made. ${a.reason}`),
      a.conflicts.map(c => h("p", { class: "note" }, `Conflict with ${c.title}: “${c.other}”`))) : "",
    stage(a ? 6 : 5, "Timing", `${plural(t.spans.length, "step")}, trace ${t.id.slice(0, 12)}`, waterfall(t)));
}

export function waterfall(t) {
  const total = Math.max(t.ms, 1), depth = {}; t.spans.forEach(s => depth[s.id] = (depth[s.parent] ?? -1) + 1);
  return h("div", { class: "wf" }, t.spans.slice(0, 200).flatMap(s => { const tip = Object.entries(s.attrs).map(([k, v]) => `${k}: ${v}`).join("\n"); return [h("span", { class: "clip" + (s.error ? " bad" : ""), style: `padding-left:${depth[s.id] * 12}px`, title: s.error || tip }, s.name.replaceAll("_", " ")), h("span", { class: "track", title: s.error || tip }, h("i", { class: s.error ? "e" : "", style: `left:${Math.min(s.offset / total * 100, 99.5)}%;width:${Math.min(s.ms / total * 100, 100)}%` })), h("span", { class: "num mute" }, ms(s.ms))]; }));
}
