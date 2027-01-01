import { h, api, act, toast, head, table, plural, when, jobLine, field, empty } from "./lib.js";

export async function show(box, id) {
  if (id) return detail(box, id);
  const jobsBox = h("div", { class: "stack" }), list = h("div"), file = h("input", { type: "file", multiple: true, hidden: true, onchange: () => up([...file.files]) });
  const coll = h("input", { value: "default", maxLength: 40, pattern: "[\\w -]{1,40}", style: "width:130px", "aria-label": "Collection" }), find = h("input", { type: "search", placeholder: "Filter by name", "aria-label": "Filter by name", oninput: () => draw() });
  let docs = [], stop = false, busy = -1;
  const up = async files => {
    if (!files.length) return;
    const f = new FormData(); files.forEach(x => f.append("files", x)); f.append("collection", coll.value.trim() || "default");
    try {
      const r = await api("/documents", { method: "POST", body: f }), bad = r.filter(x => x.error), dup = r.filter(x => x.duplicate);
      toast(bad.length ? bad.map(x => `${x.filename}: ${x.error}`).join(" ") : dup.length === r.length ? "Already in the library." : `${plural(r.length - dup.length, "file")} added.`);
    } catch (e) { toast(e.message); }
    file.value = ""; poll();
  };
  const drop = h("div", { class: "drop", ondragover: e => { e.preventDefault(); drop.classList.add("on"); }, ondragleave: () => drop.classList.remove("on"), ondrop: e => { e.preventDefault(); drop.classList.remove("on"); up([...e.dataTransfer.files]); } },
    h("button", { class: "primary", onclick: () => file.click() }, "Upload files"), file, h("span", { class: "mute" }, "or drop them here. PDF, Word, Excel, PowerPoint, images, web pages, data, code, or a ZIP of a repository."), h("span", { class: "grow" }), h("label", { class: "row small" }, h("span", { class: "mute" }, "Collection"), coll));
  const draw = () => {
    const q = find.value.toLowerCase(), rows = docs.filter(d => (d.title + d.filename).toLowerCase().includes(q));
    list.replaceChildren(docs.length ? table(["Name", "Type", "Collection", ["Pages"], ["Tables"], ["Images"], ["Passages"], ""], rows.map(d => h("tr", {},
      h("td", {}, h("a", { href: "#documents/" + d.id }, d.title), d.warnings?.length ? h("div", { class: "small warn" }, d.warnings[0], d.warnings.length > 1 ? ` (+${d.warnings.length - 1} more)` : "") : ""), h("td", {}, d.type), h("td", {}, d.collection), h("td", { class: "num" }, d.pages), h("td", { class: "num" }, d.tables || "–"), h("td", { class: "num" }, d.images || "–"), h("td", { class: "num" }, d.chunks),
      h("td", { class: "num" }, confirmButton("Delete", async () => { await api("/documents/" + d.id, { method: "DELETE" }); toast(`${d.title} deleted.`); await load(); }))))) : empty("No documents yet."));
  };
  const load = async () => { docs = await api("/documents"); draw(); };
  const poll = async () => {
    const js = (await api("/jobs")).filter(j => j.kind !== "evaluate" && (j.status === "queued" || j.status === "running" || j.status === "failed"));
    const n = js.filter(j => j.status !== "failed").length;
    jobsBox.replaceChildren(...js.slice(0, 12).map(j => h("div", { class: "row" }, jobLine(j), j.status === "failed" && [h("button", { class: "link small", onclick: act(async () => { await api(`/jobs/${j.id}/retry`, { json: {} }); poll(); }) }, "Try again"), h("button", { class: "link small", onclick: act(async () => { await api("/jobs/" + j.id, { method: "DELETE" }); poll(); }) }, "Dismiss")])), js.length > 12 ? h("p", { class: "small mute" }, `and ${js.length - 12} more`) : "");
    if (n !== busy) { busy = n; await load(); }
    return n;
  };
  (async () => { while (!stop) { let n = 0; try { n = await poll(); } catch { /* shown on next action */ } await new Promise(r => setTimeout(r, n ? 1000 : 4000)); } })();
  box.replaceChildren(head("Documents", h("span", { class: "sp" }, find), h("button", { onclick: act(async () => { await api("/sample", { json: {} }); poll(); }) }, "Load sample documents")), h("div", { class: "stack" }, drop, jobsBox, list));
  return () => { stop = true; };
}

export function confirmButton(label, fn) {  // asks in place: the second click within four seconds does it
  const b = h("button", { class: "link danger small" }, label);
  let armed;
  b.onclick = async () => {
    if (!armed) { b.textContent = `${label} for good?`; armed = setTimeout(() => { armed = null; b.textContent = label; }, 4000); return; }
    clearTimeout(armed); armed = null; b.disabled = true;
    try { await fn(); } catch (e) { toast(e.message); } b.disabled = false; b.textContent = label;
  };
  return b;
}

async function detail(box, id) {
  const d = await api("/documents/" + id), out = h("div"), view = { all: "Everything", table: "Tables", image: "Images" };
  let only = "all", page = "";
  const pages = d.pages.length > 1 ? h("select", { "aria-label": "Page", onchange: e => { page = e.target.value; draw(); } }, h("option", { value: "" }, "All pages"), d.pages.map(p => h("option", { value: p.number }, p.label || `Page ${p.number}`))) : "";
  const count = k => d.blocks.filter(b => b.kind === k).length;
  const seg = h("div", { class: "seg" }, Object.entries(view).filter(([k]) => k === "all" || count(k)).map(([k, t]) => h("button", { "aria-pressed": String(k === only), onclick: e => { only = k; [...seg.children].forEach(x => x.setAttribute("aria-pressed", String(x === e.target))); draw(); } }, k === "all" ? t : `${t} (${count(k)})`)));
  const draw = () => {
    const bs = d.blocks.filter(b => (only === "all" || b.kind === only) && (!page || (b.page <= +page && (b.page_end || b.page) >= +page)));
    let last;
    out.replaceChildren(...bs.slice(0, 1500).map(b => {
      const mark = b.page && b.page !== last ? h("span", { class: "p" }, `p. ${b.page}`) : ""; last = b.page;
      const body = b.kind === "heading" ? h("h" + Math.min(b.level + 1, 4), { style: "margin:10px 0 0" }, b.text) : b.kind === "code" ? h("pre", {}, b.text) : b.image ? [h("img", { src: "/api/images/" + b.image, alt: b.text.slice(0, 200), loading: "lazy" }), h("p", { class: "small mute", style: "white-space:pre-wrap" }, b.text)]
        : b.table ? grid(b.table, b) : h("p", { style: "margin:0;white-space:pre-wrap" }, b.kind === "list" && !/^\W|^\d/.test(b.text) ? "• " + b.text : b.text);
      return h("div", { class: "block" }, mark, body);
    }), bs.length > 1500 ? empty(`Showing the first 1,500 of ${bs.length} blocks. Choose a page to see the rest.`) : "");
  };
  const ocr = d.pages.filter(p => p.method === "ocr");
  box.replaceChildren(h("p", {}, h("a", { href: "#documents" }, "All documents")), head(d.title, h("span", { class: "sp" }), pages, seg, d.has_file && h("a", { href: `/api/documents/${id}/file` }, "Download original")),
    h("p", { class: "mute" }, [d.filename, plural(d.pages.length, "page"), ocr.length ? `${plural(ocr.length, "page")} read with OCR, ${Math.round(ocr.reduce((a, p) => a + (p.confidence || 0), 0) / ocr.length * 100)}% mean confidence` : null].filter(Boolean).join(" · ")),
    ...(d.warnings || []).map(w => h("p", { class: "note" }, w)), d.entities.length ? h("details", { class: "small" }, h("summary", {}, "Names and codes found"), h("p", {}, d.entities.map(e => `${e.name} (${e.n})`).join(", "))) : "", out);
  draw();
}

const grid = (t, b) => h("div", { class: "scroll" }, h("p", { class: "small", style: "margin:4px 0" }, h("strong", {}, t.title || "Table"), h("span", { class: "mute" }, ` ${plural(t.rows.length, "row")}${b.page_end > b.page ? `, pages ${b.page}–${b.page_end}` : ""}`)),
  h("table", { class: "grid-table", style: "width:auto" }, h("thead", {}, h("tr", {}, t.headers.map(x => h("th", {}, x)))), h("tbody", {}, t.rows.slice(0, 300).map((r, i) => h("tr", { title: t.row_refs[i] }, r.map(c => h("td", {}, c)))))), t.rows.length > 300 ? empty(`${t.rows.length - 300} more rows`) : "");
