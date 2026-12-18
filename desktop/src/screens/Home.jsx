import React from "react";
import { Header, Card, Btn, Badge, Ring, Stat } from "../ui.jsx";
import { STEPS } from "../steps.js";

export default function Home({ go, done, overview, state, engagement, runId }) {
  const count = STEPS.filter((s) => done[s.id]).length;
  const pct = Math.round((count / STEPS.length) * 100);
  const next = STEPS.find((s) => !done[s.id]);
  const a4a = state?.catalog?.a4a;
  const a4b = state?.catalog?.a4b;
  return (
    <>
      <Header eyebrow={engagement || "No engagement open"} title="Overview">
        {next && <Btn onClick={() => go(next.id)}>Continue: {next.label}</Btn>}
      </Header>
      <div className="grid3">
        <div className="hero">
          <Ring pct={pct} />
          <div><div className="hero-title">{count} of {STEPS.length} steps done</div><p>Each step's status comes from the engagement's own files. Pick up where you left off.</p></div>
        </div>
        <Stat tone="lime" label="Tests in the program" value={a4a ? a4a.implemented + a4b.implemented : "–"} sub={a4a ? `${a4a.implemented} Basic Analytics and ${a4b.implemented} Fraud Risk Analytics tests, in program order` : "Loading…"} />
        <Stat label="Open exceptions" value={done.run ? (overview?.open_exceptions ?? 0).toLocaleString("en-IN") : "–"} sub={done.run ? "In the latest run, awaiting a disposition" : "Run the tests first"} />
      </div>
      <div className="split">
        <Card className="grow2">
          <h2>Stages</h2>
          <ol className="timeline">
            {STEPS.map((s, i) => (
              <li key={s.id}>
                <span className={"tl-dot" + (done[s.id] ? " done" : s === next ? " cur" : "")}>{done[s.id] ? "✓" : i + 1}</span>
                <button className="tl-row" onClick={() => go(s.id)}>
                  <span className="grow left"><b>{s.label}</b></span>
                  <Badge tone={done[s.id] ? "lime" : s === next ? "violet" : "gray"}>{done[s.id] ? "Done" : s === next ? "Up next" : "Waiting"}</Badge>
                </button>
              </li>
            ))}
          </ol>
          {overview && overview.needs_mapping.length > 0 && <p className="err">Key columns not mapped for: {overview.needs_mapping.join(", ")}. Open Column mapping.</p>}
        </Card>
        <Card className="grow1">
          <h2>Tools</h2>
          <p className="sub">Look into the data at any step.</p>
          <div className="stack">
            {[["find", "Find records", "Any LAN, customer, agent or value across every report loaded"], ["settings", "Analytics settings", "Threshold, financial year, holidays and the tests' parameters"], ["sql", "SQL workbench", "Your own queries on the loaded data, read-only"], ["system", "System monitor", "Memory and processor use, engine limits"]].map(([id, t, sub]) => (
              <button key={id} className="tl-row" onClick={() => go(id)}><span className="grow left"><b>{t}</b><br /><span className="muted small">{sub}</span></span><span className="muted">→</span></button>
            ))}
          </div>
          {runId && <>
            <hr className="sep" />
            <h3>Outputs of the latest run</h3>
            <p className="muted small" style={{ margin: 0 }}>The analytics workbook (Summary, MIS and Charts, Basic Analytics, Fraud Risk Analytics, exception register, BC fee schedule and more) with CSV exception lists, and a PDF summary.</p>
            <div><Btn kind="ghost" onClick={() => go("outputs")}>Go to Outputs</Btn></div>
          </>}
        </Card>
      </div>
    </>
  );
}
