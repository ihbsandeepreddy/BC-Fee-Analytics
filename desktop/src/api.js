// Client for the local BC Fee Analytics API (python -m bcfee desktop). The launcher opens the
// app at /?t=<per-run token>; the page keeps the token for this tab (so a reload works) and
// takes it out of the address bar. The server never puts it in a page, because any local
// user can fetch those. In `npm run dev` it comes from VITE_BCFEE_TOKEN.
function readToken() {
  const url = new URL(window.location.href);
  const fromUrl = url.searchParams.get("t");
  if (fromUrl) {
    try { sessionStorage.setItem("bcfee-token", fromUrl); } catch { /* storage off */ }
    url.searchParams.delete("t");
    window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    return fromUrl;
  }
  let stored = null;
  try { stored = sessionStorage.getItem("bcfee-token"); } catch { /* storage off */ }
  return stored || import.meta.env.VITE_BCFEE_TOKEN || "";
}
export const TOKEN = readToken();

let piiKey = "";
export const setPiiKey = (k) => { piiKey = k || ""; };

// The window sends at most six requests at a time. Screens that read the whole book can take
// minutes the first time, so they share two of the six and never hold up the others; asking
// again for one that is still on its way waits for that one.
const SLOW = /\/(fee-tranches|portfolio|moves|schedules|categories|sql|find|lan)\b/;
const waiting = [], underway = new Map();
let slots = 2;
async function slow(run) {
  if (slots > 0) slots -= 1; else await new Promise((go) => waiting.push(go));
  try { return await run(); } finally { const next = waiting.shift(); if (next) next(); else slots += 1; }
}
function call(method, path, opts = {}) {
  const get = method === "GET", key = path + JSON.stringify(opts.query || {}) + piiKey;
  if (get && underway.has(key)) return underway.get(key);
  const p = SLOW.test(path) ? slow(() => send(method, path, opts)) : send(method, path, opts);
  if (!get) return p;
  underway.set(key, p);
  const done = () => underway.delete(key);
  p.then(done, done);
  return p;
}

async function send(method, path, { body, raw, query } = {}) {
  const qs = query ? "?" + new URLSearchParams(Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== "")) : "";
  const headers = { "X-Bcfee-Token": TOKEN };
  if (piiKey) headers["X-Bcfee-Key"] = piiKey;
  let payload;
  if (raw !== undefined) { payload = raw; headers["Content-Type"] = "application/octet-stream"; }
  else if (body !== undefined) { payload = JSON.stringify(body); headers["Content-Type"] = "application/json"; }
  let res;
  try {
    res = await fetch("/api" + path + qs, { method, headers, body: payload });
  } catch {
    throw new Error("Cannot reach the BC Fee Analytics engine. Close this window and open BC Fee Analytics again from its desktop icon.");
  }
  if (path.startsWith("/e/") && path.includes("/exports/file")) {
    if (!res.ok) throw new Error((await res.json()).error || res.statusText);
    return res.blob();
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status });
  return data;
}

const e = (name) => "/e/" + encodeURIComponent(name);

export const api = {
  state: () => call("GET", "/state"),
  setWorkspace: (path) => call("POST", "/workspace", { body: { path } }),
  create: (name, extra = {}) => call("POST", "/engagements", { body: { name, ...extra } }),
  demo: (name, loans) => call("POST", "/demo", { body: { name, loans } }),
  job: (id) => call("GET", "/jobs/" + id),
  folder: (path, recursive) => call("GET", "/folder", { query: { path, recursive: recursive ? "1" : "" } }),
  pickFolder: (initial) => call("POST", "/pick-folder", { body: { initial: initial || "" } }),
  pickFiles: (initial) => call("POST", "/pick-files", { body: { initial: initial || "" } }),
  loadTasks: (name) => call("GET", e(name) + "/load-tasks"),
  loadPaths: (name, body) => call("POST", e(name) + "/load-paths", { body: { ...body, background: true } }),
  overview: (name) => call("GET", e(name)),
  files: (name) => call("GET", e(name) + "/files"),
  freeSpace: (name) => call("POST", e(name) + "/free-space", { body: {} }),
  loads: (name) => call("GET", e(name) + "/loads"),
  upload: (name, file, opts) => file.arrayBuffer().then((buf) => call("POST", e(name) + "/upload", { raw: buf, query: { file: file.name, background: "1", ...opts } })),
  loadFolder: (name, body) => call("POST", e(name) + "/load-folder", { body: { ...body, background: true } }),
  mapping: (name) => call("GET", e(name) + "/mapping"),
  saveMapping: (name, report, updates, how) => call("POST", e(name) + "/mapping", { body: { report, updates, ...how, rebuild: true, background: true } }),
  categories: (name) => call("GET", e(name) + "/categories"),
  saveCategories: (name, maps) => call("POST", e(name) + "/categories", { body: { maps } }),
  readiness: (name) => call("GET", e(name) + "/readiness"),
  moves: (name) => call("GET", e(name) + "/moves"),
  portfolio: (name) => call("GET", e(name) + "/portfolio"),
  feeTranches: (name, month, q, version) => call("GET", e(name) + "/fee-tranches", { query: { ...(month && { month }), ...(q && { q }), ...(version && { version }) } }),
  lan: (name, lan) => call("GET", e(name) + "/lan/" + encodeURIComponent(lan)),
  runChecks: (name, body) => call("POST", e(name) + "/runs", { body }),
  checks: (name, run) => call("GET", e(name) + "/runs/" + run + "/checks"),
  exceptions: (name, run, query) => call("GET", e(name) + "/runs/" + run + "/exceptions", { query }),
  dispose: (name, body) => call("POST", e(name) + "/dispositions", { body }),
  review: (name, run) => call("GET", e(name) + "/review", { query: run ? { run } : {} }),
  reviewSign: (name, body) => call("POST", e(name) + "/review/sign", { body }),
  reviewNote: (name, body) => call("POST", e(name) + "/review/notes", { body }),
  schedules: (name, run) => call("GET", e(name) + "/schedules", { query: run ? { run } : {} }),
  exports: (name) => call("GET", e(name) + "/exports"),
  exportRun: (name, kind, run_id) => call("POST", e(name) + "/exports", { body: { kind, run_id, background: true } }),
  download: (name, path) => call("GET", e(name) + "/exports/file", { query: { path } }),
  openExport: (name, path, reveal = false) => call("POST", e(name) + "/exports/open", { body: { path, reveal } }),
  settings: (name) => call("GET", e(name) + "/settings"),
  saveSettings: (name, settings) => call("POST", e(name) + "/settings", { body: { settings } }),
  exportConfig: (name) => call("POST", e(name) + "/config/export", { body: {} }),
  importConfig: (name, config, opts) => call("POST", e(name) + "/config/import", { body: { config, ...opts } }),
  sources: (name) => call("GET", e(name) + "/sources"),
  find: (name, body) => call("POST", e(name) + "/find", { body }),
  sqlSchema: (name) => call("GET", e(name) + "/sql"),
  sql: (name, query, exp = false) => call("POST", e(name) + "/sql", { body: { query, export: exp } }),
  system: () => call("GET", "/system"),
  systemLimits: (body) => call("POST", "/system/limits", { body }),
  systemClear: () => call("POST", "/system/clear", { body: {} }),
};

// Poll a background task until it ends; onTick gets each update.
export async function waitJob(job, onTick) {
  let j = job;
  while (j.state === "running" || j.state === "queued") {
    onTick && onTick(j);
    await new Promise((r) => setTimeout(r, 400));
    j = await api.job(j.id);
  }
  onTick && onTick(j);
  if (j.state === "failed") throw new Error(j.error || "Task failed");
  return j;
}

export const money = (v) => {
  if (v === null || v === undefined || v === "") return "-";
  const n = Number(v);
  return Number.isFinite(n) ? "₹ " + n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : String(v);
};
export const crore = (v) => (v === null || v === undefined ? "-" : "₹ " + (Number(v) / 1e7).toLocaleString("en-IN", { maximumFractionDigits: 2 }) + " cr");
export const count = (v) => (v === null || v === undefined ? "-" : Number(v).toLocaleString("en-IN"));

export const bytes = (v) => {
  if (v === null || v === undefined) return "-";
  const u = ["B", "KB", "MB", "GB", "TB"]; let n = Number(v), i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return n.toLocaleString("en-IN", { maximumFractionDigits: i > 2 ? 1 : 0 }) + " " + u[i];
};
// 2026-10-31 as 31-10-2026
export const monthName = (d) => new Date(String(d).slice(0, 10) + "T00:00:00").toLocaleDateString("en-GB", { month: "short", year: "numeric" });
export const dmy = (d) => (d ? String(d).slice(0, 10).split("-").reverse().join("-") : "");
export const pct = (v, d = 1) => (v === null || v === undefined || v === "" ? "-" : Number(v).toFixed(d) + "%");

// Tell the engine a window is still open. The one-click launcher stops the engine when no
// window has called it for a few minutes (Chromium slows timers in hidden windows to once a
// minute, which is still often enough).
if (TOKEN) setInterval(() => { fetch("/api/ping", { headers: { "X-Bcfee-Token": TOKEN } }).catch(() => {}); }, 30000);

/** A stored UTC time ("2026-12-18T11:10:00") in India Standard Time: "18-Dec-2026 16:40 IST". */
export const ist = (t) => {
  if (!t) return "";
  const s = String(t);
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s.replace(" ", "T") + "Z");
  if (Number.isNaN(d.getTime())) return s;
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(d).map((x) => [x.type, x.value]));
  return `${p.day}-${p.month}-${p.year} ${p.hour}:${p.minute} IST`;
};
