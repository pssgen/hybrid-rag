// Small DOM and API helpers. Text always goes in as text nodes, so document content can never run as HTML.
export const h = (tag, props = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k in e && !["list", "form", "style"].includes(k)) e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...kids.flat(9).filter(k => k != null && k !== false).map(k => k instanceof Node ? k : String(k)));
  return e;
};
export async function api(url, opt = {}) {
  if (opt.json !== undefined) opt = { method: "POST", ...opt, headers: { "content-type": "application/json" }, body: JSON.stringify(opt.json) };
  let r;
  try { r = await fetch("/api" + url, opt); } catch { throw Error("The app is not responding. Check that it is still running."); }
  const b = await r.json().catch(() => null);
  if (!r.ok) throw Error(typeof b?.detail === "string" ? b.detail : Array.isArray(b?.detail) ? b.detail.map(d => `${d.loc?.slice(1).join(".")}: ${d.msg}`).join("; ") : `Request failed (${r.status})`);
  return b;
}
let timer;
export const toast = m => { const t = document.getElementById("toast"); t.textContent = m; t.className = "on"; clearTimeout(timer); timer = setTimeout(() => t.className = "", 4500); };
export const act = fn => async e => { const b = e?.currentTarget; if (b) b.disabled = true; try { await fn(e); } catch (x) { toast(x.message); } finally { if (b) b.disabled = false; } };
export const pct = (x, d = 0) => x == null ? "–" : (x * 100).toFixed(d) + "%";
export const ms = x => x == null ? "–" : x >= 1000 ? (x / 1000).toFixed(1) + " s" : Math.round(x) + " ms";
export const when = s => new Date(s).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
export const plural = (n, w) => `${Number(n).toLocaleString()} ${w}${n === 1 ? "" : "s"}`;
export const field = (label, input, hint) => h("label", { class: "f", title: hint || "" }, h("span", {}, label), input);
export const select = (opts, value, props = {}) => h("select", props, opts.map(o => { const [v, t] = Array.isArray(o) ? o : [o, o]; return h("option", { value: v, selected: String(v) === String(value) }, t); }));
export const check = (label, checked, props = {}) => h("label", { class: "c" }, h("input", { type: "checkbox", checked, ...props }), label);
export const table = (head, rows, props = {}) => h("div", { class: "scroll" }, h("table", props, h("thead", {}, h("tr", {}, head.map(x => typeof x === "string" ? h("th", {}, x) : h("th", { class: "num" }, x[0])))), h("tbody", {}, rows)));
export const head = (title, ...right) => h("div", { class: "head" }, h("h1", {}, title), right);
export const empty = (...k) => h("p", { class: "mute" }, k);
// Poll a job until it ends; onstep gets every update.
export async function follow(id, onstep) {
  for (;;) {
    const j = (await api("/jobs")).find(x => x.id === id);
    if (!j) return null;
    onstep?.(j);
    if (j.status === "done") return j;
    if (j.status === "failed") throw Error(j.error || "The job failed");
    await new Promise(r => setTimeout(r, 900));
  }
}
export const jobLine = j => h("div", { class: "row small" }, h("progress", { value: j.progress || 0, max: 1, "aria-label": j.label }), h("span", {}, j.label), h("span", { class: j.status === "failed" ? "bad" : "mute" }, j.error || j.stage));
