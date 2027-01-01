import { h, api, act, pct, toast, select, plural } from "./lib.js";

const turns = [];  // kept while the page is open, so switching areas does not lose the conversation
let chosen = null, scope = null, provider = null, draft = "";
const level = c => c >= .75 ? ["High confidence", "ok"] : c >= .5 ? ["Medium confidence", "warn"] : ["Low confidence", "bad"];
const place = x => [x.title, x.heading && x.heading !== x.title ? x.heading : null, x.page ? `page ${x.page}${x.page_end > x.page ? "–" + x.page_end : ""}` : null].filter(Boolean).join(", ");

export async function show(box) {
  const [docs, opt, st] = await Promise.all([api("/documents"), api("/options"), api("/settings")]);
  provider ??= st.settings.provider;
  const mine = docs.some(d => d.collection !== "sample");
  if (scope == null || (scope && !opt.collections.includes(scope))) scope = mine && docs.some(d => d.collection === "sample") ? opt.collections.find(c => c !== "sample") : "";
  const list = h("div"), side = h("aside", { class: "sources", "aria-label": "Sources" });
  const input = h("textarea", { rows: 2, placeholder: "Ask a question about your documents", "aria-label": "Question", maxLength: 2000, value: draft, oninput: e => draft = e.target.value, onkeydown: e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } } });
  const go = h("button", { class: "primary", onclick: () => send() }, "Ask");
  const names = { default: "My documents", sample: "Sample documents" };

  const paint = () => { greet.hidden = turns.length > 0; list.replaceChildren(...turns.map(turn)); sources(); };
  function sources(cite) {
    const t = chosen || turns.at(-1);
    if (!t?.hits) return side.replaceChildren();
    side.replaceChildren(h("h2", {}, t.answer && !t.answer.answerable ? "Closest passages" : "Sources"), t.hits.length ? "" : h("p", { class: "mute" }, "No passage matched."), ...t.hits.map(s => {
      const on = cite?.source === s.n, text = h("div", { class: "t small" });
      const i = on && cite.quote_start != null ? cite.quote_start : -1;
      if (i >= 0) text.append(s.text.slice(0, i), h("mark", {}, s.text.slice(i, cite.quote_end)), s.text.slice(cite.quote_end)); else text.append(s.text);
      const el = h("div", { class: "src" + (on ? " on" : "") }, h("div", { class: "row" }, h("span", { class: "cite" }, s.n), h("a", { class: "grow", href: `#documents/${s.doc}` }, place(s))), text,
        on && cite.cells && h("p", { class: "small", style: "margin:8px 0 0" }, "Cells used: ", cite.cells.slice(0, 8).map(c => `${c.label} / ${c.header} = ${c.value} (${c.ref})`).join("; "), cite.cells.length > 8 ? ` and ${cite.cells.length - 8} more` : ""),
        !on && s.text.length > 260 && h("button", { class: "link small", onclick: e => { const o = el.classList.toggle("open"); e.target.textContent = o ? "Show less" : "Show more"; } }, "Show more"));
      if (on) requestAnimationFrame(() => el.scrollIntoView({ block: "nearest" }));
      return el;
    }));
  }
  function turn(t) {
    const a = t.answer, out = h("div", { class: "turn" }, h("div", { class: "q" }, t.q));
    if (t.rewritten) out.append(h("p", { class: "small mute" }, `Understood as: ${t.rewritten}`));
    if (t.error) out.append(h("p", { class: "note err" }, t.error));
    else if (!a) out.append(h("p", { class: "mute", role: "status" }, t.hits ? `Found ${plural(t.hits.length, "passage")}. Writing and checking the answer. ` : "Searching. ", t.clock));
    else {
      out.append(h("p", { class: a.answerable ? "a" : "a mute" }, a.answer));
      if (!a.answerable && a.reason) out.append(h("p", {}, a.reason));
      const same = a.claims.length === 1 && a.claims[0].text === a.answer;
      if (a.claims.length) out.append(h("ul", { class: "claims" }, a.claims.map(c => h("li", {}, same ? "Source " : c.text + " ", h("button", { class: "cite", "aria-label": `Show source ${c.source}`, onclick: () => { chosen = t; sources(c); if (innerWidth <= 1060) side.scrollIntoView(); } }, c.source), c.method === "calculation" && h("span", { class: "small mute" }, " calculated from the table")))));
      for (const c of a.conflicts) out.append(h("div", { class: "note" }, h("strong", {}, "The sources disagree."), h("p", { style: "margin:4px 0 0" }, `${[c.title, c.heading].filter(Boolean).join(", ")}: “${c.other}”`)));
      for (const n of a.notes || []) out.append(h("p", { class: "note" }, n));
      const [word, cls] = level(a.confidence);
      out.append(h("div", { class: "row small", style: "margin-top:10px" }, a.answerable && h("span", { class: cls }, `${word}, ${pct(a.confidence)}`), h("a", { href: `#debugger/${a.trace_id}` }, "Inspect how this was found"),
        t !== (chosen || turns.at(-1)) && h("button", { class: "link", onclick: () => { chosen = t; paint(); } }, "Show sources")));
      const gone = a.rejected.filter(r => r.text);
      if (gone.length) out.append(h("details", { class: "small", style: "margin-top:8px" }, h("summary", {}, `${plural(gone.length, "statement")} withheld`), gone.map(r => h("p", {}, r.text, " ", h("span", { class: "mute" }, r.reason ? `(${r.reason})` : "(part of an answer that was not reliable enough)")))));
    }
    return out;
  }
  async function send(text) {
    const q = (text ?? input.value).trim();
    if (q.length < 2 || go.disabled) return;
    input.value = draft = ""; go.disabled = true; chosen = null;
    const t = { q, clock: h("span") }, t0 = Date.now(), prev = turns.at(-1)?.q;
    turns.push(t); paint();
    list.lastChild.scrollIntoView({ block: "nearest" });
    const tick = setInterval(() => { const s = Math.round((Date.now() - t0) / 1000); t.clock.textContent = s > 2 ? `${s} s` : ""; }, 500);
    try {
      const r = await fetch("/api/ask", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ question: q, provider, previous: prev, filters: { collection: scope || null } }) });
      if (!r.ok) { const b = await r.json().catch(() => null); throw Error(typeof b?.detail === "string" ? b.detail : `Request failed (${r.status})`); }
      const rd = r.body.pipeThrough(new TextDecoderStream()).getReader();
      for (let buf = ""; ;) {
        const { value, done } = await rd.read();
        if (done) break;
        const lines = (buf += value).split("\n"); buf = lines.pop();
        for (const { event, data } of lines.map(l => JSON.parse(l))) {
          if (event === "error") throw Error(data.detail);
          t.hits = data.hits;
          if (event === "retrieval") t.rewritten = data.rewritten ? data.question : null; else t.answer = data;
          paint();
        }
      }
      if (!t.answer) throw Error("The connection closed before the answer was finished.");
    } catch (e) { t.error = e.message; }
    clearInterval(tick); go.disabled = false; paint();
    list.lastChild?.scrollIntoView({ block: "nearest" }); input.focus();
  }

  const greet = h("h1", { style: "margin:8vh 0 18px" }, docs.length ? "What do you want to know?" : "");
  const composer = h("div", { class: "composer" }, h("div", { class: "box" }, input, h("div", { class: "row" },
    select([["", "All documents"], ...opt.collections.map(c => [c, names[c] || c])], scope, { "aria-label": "Search in", onchange: e => scope = e.target.value }),
    select([["extractive", "Quote the sources (fast)"], ["ollama", "Local LLM (slow on CPU)"], ["claude", "Claude"]], provider, { "aria-label": "Answer with", onchange: e => provider = e.target.value }),
    turns.length ? h("button", { class: "link small", onclick: () => { turns.length = 0; chosen = null; show(box); } }, "New conversation") : "", h("span", { class: "grow" }), go)));
  const intro = docs.length ? "" : h("div", { class: "panel stack" }, h("h1", {}, "Add documents to get started"), h("p", {}, "Upload your own files, or load a set of invented sample documents to try it out."),
    h("div", { class: "row" }, h("a", { href: "#documents" }, "Upload documents"), h("button", { onclick: act(async () => { await api("/sample", { json: {} }); toast("Loading the samples. Progress is shown in Documents."); location.hash = "documents"; }) }, "Load samples")));
  box.replaceChildren(h("div", { class: "ask" }, h("div", {}, intro, greet, list, composer), side));
  paint(); input.focus({ preventScroll: true });
}
