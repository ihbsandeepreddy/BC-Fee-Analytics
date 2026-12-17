import React, { useEffect, useRef, useState } from "react";
import { Header, Card, Btn, Field, Msg, Stat } from "../ui.jsx";
import { api, bytes } from "../api.js";
import { Gauge, Spark } from "../charts.jsx";

const POINTS = 60; // two minutes at one reading every 2 s

export default function System() {
  const [s, setS] = useState(null);
  const [hist, setHist] = useState({ cpu: [], mem: [], app: [] });
  const [mem, setMem] = useState("");
  const [threads, setThreads] = useState("");
  const [msg, setMsg] = useState(["", ""]);
  const [paused, setPaused] = useState(false);
  const first = useRef(true);
  useEffect(() => {
    let live = true;
    const tick = async () => {
      try {
        const r = await api.system();
        if (!live) return;
        setS(r);
        if (first.current) { setMem(String(parseFloat(r.limits.memory_limit) || "")); setThreads(String(r.limits.threads)); first.current = false; }
        setHist((h) => ({
          cpu: [...h.cpu, r.cpu_pct ?? 0].slice(-POINTS),
          mem: [...h.mem, r.memory_used_pct ?? 0].slice(-POINTS),
          app: [...h.app, r.memory_total ? (r.app_memory / r.memory_total) * 100 : 0].slice(-POINTS),
        }));
      } catch (e) { setMsg(["err", e.message]); }
    };
    tick();
    const id = setInterval(() => { if (!paused) tick(); }, 2000);
    return () => { live = false; clearInterval(id); };
  }, [paused]);
  const apply = async () => {
    setMsg(["", ""]);
    try { const r = await api.systemLimits({ memory_gb: mem, threads }); setS(r); setMsg(["ok", `Saved. The engine now uses up to ${r.limits.memory_limit} and ${r.limits.threads} threads for loads, checks and queries.`]); }
    catch (e) { setMsg(["err", e.message]); }
  };
  const clear = async () => {
    try { const r = await api.systemClear(); setS(r); setMsg(["ok", `Freed ${bytes(r.freed)} of temporary overflow files.`]); }
    catch (e) { setMsg(["err", e.message]); }
  };
  const totalGb = s ? s.memory_total / 1024 ** 3 : 0;
  const advice = s && s.memory_available / 1024 ** 3 < 2
    ? "Less than 2 GB of memory is free. Close other programs before a large load, or lower the engine's memory so it spills to disk instead of failing."
    : s && s.cpu_pct > 85 ? "The processor is busy. A load or run will be slower until other programs finish." : "The computer has room to work.";

  return (
    <>
      <Header eyebrow="Tools" title="System monitor">
        <span className="muted small"><span className="live" />{paused ? "Paused" : "Live, every 2 seconds"}</span>
        <Btn kind="ghost" onClick={() => setPaused(!paused)}>{paused ? "Resume" : "Pause"}</Btn>
      </Header>
      <Msg tone={msg[0]}>{msg[1]}</Msg>
      {!s ? <div className="skeleton" style={{ height: 220 }} /> : (
        <>
          <div className="grid3">
            <Card><Gauge value={s.cpu_pct} label="Processor (whole computer)" sub={`${s.cpus} logical processors`} /><Spark values={hist.cpu} /></Card>
            <Card><Gauge value={s.memory_used_pct} label="Memory in use" sub={`${bytes(s.memory_total - s.memory_available)} of ${bytes(s.memory_total)}`} /><Spark values={hist.mem} color="#ff6fa8" /></Card>
            <Card><Gauge value={s.memory_total ? (s.app_memory / s.memory_total) * 100 : 0} tone="#22b07d" label="Lekhāparīkṣā engine" sub={`${bytes(s.app_memory)} · CPU ${s.app_cpu_pct ?? 0}%`} /><Spark values={hist.app} color="#22b07d" /></Card>
          </div>
          <div className="grid3">
            <Stat tone="violet" label="Memory free" value={bytes(s.memory_available)} sub={advice} />
            <Stat label="Engine limits" value={`${String(s.limits.memory_limit).replace(/([0-9.]+)\s*/, "$1 ")} · ${s.limits.threads} threads`} sub={`DuckDB ${s.duckdb}. Data larger than the limit spills to disk.`} />
            <Stat tone={s.busy ? "orange" : "lime"} label="Engine task" value={s.busy ? s.busy.kind : "Idle"} sub={s.busy ? `${s.busy.done || 0} of ${s.busy.total || "?"} · ${s.busy.current || ""}` : "Nothing running"} />
          </div>
          <div className="grid2">
            <Card>
              <h2>Engine limits</h2>
              <p className="sub">The memory and processor threads the engine may use. Lower them to keep the computer responsive; raise memory for very large books. Kept for the next start.</p>
              <div className="grid4">
                <Field id="mem" label={`Memory (GB, up to ${(totalGb * 0.9).toFixed(1)})`}><input id="mem" type="number" min="0.5" step="0.5" value={mem} onChange={(e) => setMem(e.target.value)} /></Field>
                <Field id="thr" label={`Threads (1 to ${s.cpus})`}><input id="thr" type="number" min="1" max={s.cpus} value={threads} onChange={(e) => setThreads(e.target.value)} /></Field>
                <Btn onClick={apply}>Apply</Btn>
              </div>
              <div className="chips">
                {[["Light (keep the PC responsive)", Math.max(1, Math.round(totalGb * 0.15)), Math.max(1, Math.floor(s.cpus / 2))], ["Balanced", Math.max(2, Math.round(totalGb * 0.3)), Math.max(2, s.cpus - 2)], ["Maximum speed", Math.max(2, Math.round(totalGb * 0.6)), s.cpus]].map(([label, g, t]) => (
                  <button key={label} className="chip" onClick={() => { setMem(String(g)); setThreads(String(t)); }}>{label}: {g} GB · {t} threads</button>
                ))}
              </div>
            </Card>
            <Card>
              <h2>Temporary files</h2>
              <p className="sub">Overflow files the engine writes when data doesn't fit in memory. They're removed automatically; clear any left by an interrupted task here.</p>
              <div className="between"><span className="big-d">{bytes(s.spill_bytes)}</span><Btn kind="ghost" disabled={!!s.busy || !s.spill_bytes} onClick={clear}>Clear temporary files</Btn></div>
              <p className="muted small" style={{ margin: 0 }}>Data is stored compressed and read in place, so even crores of rows need only the memory set above.</p>
            </Card>
          </div>
        </>
      )}
    </>
  );
}
