import { h, api } from "./lib.js";
import * as ask from "./ask.js";
import * as documents from "./documents.js";
import * as retrieval from "./retrieval.js";
import * as debug from "./debugger.js";
import * as evaluation from "./evaluation.js";
import * as observability from "./observability.js";
import * as settings from "./settings.js";

const views = { ask: ["Ask", ask], documents: ["Documents", documents], retrieval: ["Retrieval", retrieval], debugger: ["Debugger", debug], evaluation: ["Evaluation", evaluation], observability: ["Observability", observability], settings: ["Settings", settings] };
const main = document.getElementById("main"), nav = document.getElementById("nav"), foot = h("div", { class: "foot" });
nav.append(h("div", { class: "brand" }, "Hybrid RAG"), ...Object.entries(views).map(([k, [t]]) => h("a", { href: "#" + k, id: "nav-" + k }, t)), foot);

let leave, turn = 0;
async function route() {
  const [name, arg] = location.hash.slice(1).split("/"), key = views[name] ? name : "ask", mine = ++turn;
  for (const k in views) document.getElementById("nav-" + k).toggleAttribute("aria-current", k === key);
  document.title = views[key][0] + " - Hybrid RAG";
  leave?.(); leave = null;
  const box = h("div");
  main.replaceChildren(box);
  try { const off = await views[key][1].show(box, arg && decodeURIComponent(arg)); if (mine === turn) leave = off; else off?.(); }
  catch (e) { box.replaceChildren(h("p", { class: "note err" }, e.message)); }
  api("/stats").then(s => foot.textContent = `${s.documents} documents, ${s.chunks} passages`).catch(() => foot.textContent = "Database not reachable");
}
addEventListener("hashchange", route);
route();
