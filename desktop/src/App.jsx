import React, { useCallback, useEffect, useState } from "react";
import { api, setPiiKey, ist } from "./api.js";
import { STEPS } from "./steps.js";
import Start from "./screens/Start.jsx";
import Load from "./screens/Load.jsx";
import Mapping from "./screens/Mapping.jsx";
import Readiness from "./screens/Readiness.jsx";
import RunChecks from "./screens/RunChecks.jsx";
import Exceptions from "./screens/Exceptions.jsx";
import Analytics from "./screens/Analytics.jsx";
import Outputs from "./screens/Outputs.jsx";
import Review from "./screens/Review.jsx";
import Home from "./screens/Home.jsx";
import Find from "./screens/Find.jsx";
import Settings from "./screens/Settings.jsx";
import Sql from "./screens/Sql.jsx";
import System from "./screens/System.jsx";

const SCREENS = { home: Home, start: Start, load: Load, mapping: Mapping, readiness: Readiness, find: Find, settings: Settings, run: RunChecks, exceptions: Exceptions, analytics: Analytics, review: Review, outputs: Outputs, sql: Sql, system: System };
const NO_ENG = Object.fromEntries(STEPS.map((s) => [s.id, false]));
const TOOLS = [
  { id: "sql", label: "SQL workbench", ico: "⌘" },
  { id: "system", label: "System monitor", ico: "◔" },
];

export default function App() {
  const [screen, setScreen] = useState(() => (SCREENS[window.location.hash.slice(1)] ? window.location.hash.slice(1) : "home"));
  const [state, setState] = useState(null);
  const [engagement, setEngagementRaw] = useState(() => localStorage.getItem("bcfee.engagement") || null);
  const [overview, setOverview] = useState(null);
  const [runId, setRunId] = useState(null);
  const [key, setKey] = useState("");
  const [exCheck, setExCheck] = useState(""); // a check picked on Run checks, shown on Exceptions
  const [error, setError] = useState("");

  const refreshState = useCallback(() => api.state().then(setState).catch((e) => setError(e.message)), []);
  const refresh = useCallback(async () => {
    if (!engagement) { setOverview(null); return null; }
    try {
      const o = await api.overview(engagement);
      setOverview(o);
      setRunId((r) => (r && o.runs.some((x) => x.run_id === r) ? r : o.latest_run));
      setError("");
      return o;
    } catch (e) {
      setOverview(null);
      setError(e.message);
      return null;
    }
  }, [engagement, key]);

  useEffect(() => { refreshState(); }, [refreshState]);
  useEffect(() => { refresh(); }, [refresh]);
  // A load goes on behind every screen: show how far it is in the sidebar.
  const [loading, setLoading] = useState(null);
  useEffect(() => {
    if (!engagement) { setLoading(null); return undefined; }
    let gone = false, timer;
    const look = () => api.loadTasks(engagement).then((t) => {
      if (gone) return;
      const now = t.find((x) => x.state === "running") || t.find((x) => x.state === "queued") || null;
      setLoading(now);
      timer = setTimeout(look, now ? 1500 : 5000);
    }).catch(() => { if (!gone) timer = setTimeout(look, 5000); });
    look();
    return () => { gone = true; clearTimeout(timer); };
  }, [engagement]);
  useEffect(() => {
    const onHash = () => { const h = window.location.hash.slice(1); if (SCREENS[h]) setScreen(h); };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  // An engagement that is no longer in the workspace is dropped; with none open, the one
  // worked on last is reopened (the window's address, and so its storage, changes per start).
  useEffect(() => {
    if (!state) return;
    if (engagement && !state.engagements.includes(engagement)) setEngagement(state.recent || null);
    else if (!engagement && state.recent) setEngagement(state.recent);
  }, [state]);

  const setEngagement = (name) => {
    setEngagementRaw(name);
    setRunId(null);
    setKey(""); setPiiKey("");
    if (name) localStorage.setItem("bcfee.engagement", name); else localStorage.removeItem("bcfee.engagement");
  };
  const changeKey = (k) => { setKey(k); setPiiKey(k); };
  const go = (id) => { setScreen(id); window.location.hash = id; };
  const openExceptions = (ref) => { setExCheck(ref || ""); go("exceptions"); };
  const done = overview ? overview.steps : NO_ENG;
  const ctx = { go, state, refreshState, engagement, setEngagement, overview, refresh, done, runId, setRunId, piiKey: key, changeKey, exCheck, setExCheck, openExceptions };
  const Screen = SCREENS[screen] || Home;
  const open = overview?.open_exceptions || 0;

  return (
    <div className="shell">
      <nav className="rail" aria-label="Review steps">
        <div className="rail-head">
        <div className="brand"><div className="logo" aria-hidden="true"><span className="logo-la">ल</span><span className="logo-bc">BC</span></div><div><div className="brand-name">Lekhāparīkṣā</div><div className="brand-sub">BC Fee Analytics</div></div></div>
        <button className={"nav" + (screen === "home" ? " on" : "")} onClick={() => go("home")}><span className="ico">◆</span>Overview</button>
        </div>
        <div className="rail-scroll">
        <div className="rail-label">Review steps</div>
        {STEPS.map((s, i) => (
          <button key={s.id} className={"nav" + (screen === s.id ? " on" : "")} onClick={() => go(s.id)}>
            <span className={"num" + (done[s.id] ? " done" : "")} title={done[s.id] ? "Done" : undefined}>{i + 1}</span>
            <span className="grow">{s.label}</span>
            {s.id === "load" && loading && <span className="pill" title={"Loading " + loading.files.join(", ")}>{loading.state === "queued" ? "…" : `${loading.percent}%`}</span>}
            {s.id === "exceptions" && done.run && open > 0 && <span className="pill">{open.toLocaleString("en-IN")}</span>}
          </button>
        ))}
        <div className="rail-label">Tools</div>
        {TOOLS.map((t) => (
          <button key={t.id} className={"nav" + (screen === t.id ? " on" : "")} onClick={() => go(t.id)}><span className="ico">{t.ico}</span><span className="grow">{t.label}</span></button>
        ))}
        <div className="grow" />
        <div className="note">
          {engagement ? <><b>{engagement}</b><br /></> : <><b>No engagement open.</b><br /></>}
          {overview && runId && <>Run {overview.runs.find((r) => r.run_id === runId)?.created_at && ist(overview.runs.find((r) => r.run_id === runId).created_at)}<br /></>}
          <span className="live" /><b>Runs locally.</b> Client data stays on this computer.
        </div>
        </div>
      </nav>
      <main className="main">
        {error && <div className="card banner" role="alert"><b>Something went wrong.</b> <span>{error}</span></div>}
        <div className="screen" key={screen + (engagement || "")}><Screen {...ctx} /></div>
      </main>
    </div>
  );
}
