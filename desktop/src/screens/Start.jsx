import React, { useEffect, useState } from "react";
import { Header, Card, Btn, Field, Badge, Msg } from "../ui.jsx";
import { api, waitJob } from "../api.js";

export default function Start({ go, state, refreshState, engagement, setEngagement, overview, refresh }) {
  const [name, setName] = useState("");
  const [firm, setFirm] = useState(() => localStorage.getItem("bcfee.firm") || "");
  const [frn, setFrn] = useState(() => localStorage.getItem("bcfee.frn") || "");
  const [client, setClient] = useState("");
  const [err, setErr] = useState("");
  const [ws, setWs] = useState("");
  const [demoName, setDemoName] = useState("demo");
  const [loans, setLoans] = useState(1000);
  const [demo, setDemo] = useState(null);
  const [demoErr, setDemoErr] = useState("");
  const [started, setStarted] = useState(null);
  const [now, setNow] = useState(Date.now());
  const valid = /^[A-Za-z0-9][A-Za-z0-9 _.-]{0,79}$/;

  const create = async () => {
    if (!valid.test(name.trim())) return setErr("Use letters, digits, spaces, '_', '.' or '-' (up to 80), starting with a letter or digit.");
    try {
      if (!firm.trim()) return setErr("Enter the audit firm: it goes on every sheet of the workbook and the PDF.");
      localStorage.setItem("bcfee.firm", firm.trim()); localStorage.setItem("bcfee.frn", frn.trim());
      const r = await api.create(name.trim(), { firm: firm.trim(), frn: frn.trim(), client: client.trim() });
      setErr(""); setName("");
      await refreshState();
      setEngagement(r.name);
    } catch (e) { setErr(e.message); }
  };
  const runDemo = async () => {
    if (!valid.test(demoName.trim())) return setDemoErr("Use letters, digits, spaces, '_', '.' or '-'.");
    setDemoErr(""); setStarted(Date.now());
    try {
      const job = await api.demo(demoName.trim(), Number(loans) || 1000);
      const j = await waitJob(job, setDemo);
      await refreshState();
      setEngagement(j.result.name);
    } catch (e) { setDemoErr(e.message); }
  };
  const moveWs = async () => {
    try { await api.setWorkspace(ws); setWs(""); await refreshState(); setEngagement(null); } catch (e) { setErr(e.message); }
  };
  const running = demo && demo.state === "running";
  useEffect(() => { if (!running) return; const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, [running]);
  const secs = started ? Math.max(0, Math.round((now - started) / 1000)) : 0;
  const elapsed = `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`;
  const taken = (state?.engagements || []).includes(demoName.trim());
  // Suggest a free name for the demo rather than one that is taken.
  useEffect(() => {
    const names = state?.engagements || [];
    if (demoName !== "demo" || !names.includes("demo")) return;
    let i = 2; while (names.includes(`demo-${i}`)) i += 1;
    setDemoName(`demo-${i}`);
  }, [state]);
  return (
    <>
      <Header eyebrow="Step 1" title="Start" step={engagement ? "start" : undefined} go={go} sub="Create an engagement (with the audit firm and client), open an existing one, or try the synthetic demo." />
      <div className="split">
        <Card className="grow1">
          <h2>New engagement</h2>
          <p className="muted">One folder per client per year, in {state ? <code>{state.workspace}</code> : "the workspace"}.</p>
          <Field id="eng" label="Engagement name">
            <input id="eng" value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && create()} placeholder="e.g. bfil-bc-fee-fy27" />
          </Field>
          <Field id="firm" label="Audit firm"><input id="firm" value={firm} onChange={(e) => setFirm(e.target.value)} placeholder="e.g. Brahmayya & Co." /></Field>
          <div className="split">
            <Field id="frn" label="Firm registration no. (FRN)"><input id="frn" value={frn} onChange={(e) => setFrn(e.target.value)} /></Field>
            <Field id="cli" label="Client"><input id="cli" value={client} onChange={(e) => setClient(e.target.value)} placeholder="Bharat Financial Inclusion Limited" /></Field>
          </div>
          <p className="muted small" style={{ margin: 0 }}>The firm and client go on every sheet of the workbook and the PDF; change them later in Analytics settings.</p>
          <Msg tone="err">{err}</Msg>
          <Btn onClick={create}>Create engagement</Btn>
          <details>
            <summary className="muted">Change the workspace folder</summary>
            <div className="stack" style={{ marginTop: 10 }}>
              <div className="inline">
                <input aria-label="Workspace folder" className="grow1" value={ws} onChange={(e) => setWs(e.target.value)} placeholder={state?.workspace} />
                <Btn kind="ghost" onClick={async () => { try { const r = await api.pickFolder(ws || state?.workspace); if (r.path) setWs(r.path); } catch (e) { setErr(e.message); } }}>Browse…</Btn>
              </div>
              <Btn kind="ghost" disabled={!ws.trim()} onClick={moveWs}>Use this folder</Btn>
            </div>
          </details>
        </Card>
        <Card className="grow2">
          <h2>Existing engagements</h2>
          {state && state.engagements.length === 0 && <p className="muted">None yet. Create one, or try the synthetic demo below.</p>}
          <div className="stack">
            {(state?.engagements || []).map((n) => (
              <button key={n} className={"row" + (engagement === n ? " sel" : "")} onClick={() => setEngagement(n)}>
                <span className="grow left"><b>{n}</b></span>
                {engagement === n ? <Badge tone="lime">Open</Badge> : <Badge>Open it</Badge>}
              </button>
            ))}
          </div>
          {engagement && overview && <div className="foot"><Btn onClick={() => go("load")}>Next: Load data</Btn></div>}
        </Card>
      </div>
      <div className="split">
        <Card className="grow1">
          <h2>Try with a synthetic BC book</h2>
          <p className="muted">Builds a made-up BC book (portfolio, collections, disbursements, GL fee bookings, accounts, cash, insurance, schemes and complaints) with 98 planted cases, then loads it, runs all 78 Basic Analytics and Fraud Risk Analytics tests and writes the analytics workbook (Excel + CSV) and PDF. No client data is used. Allow a few minutes; you can keep working meanwhile.</p>
          <div className="split">
            <Field id="dn" label="Engagement name"><input id="dn" value={demoName} onChange={(e) => setDemoName(e.target.value)} /></Field>
            <Field id="dl" label="Loans (1,000 to 20,000)"><input id="dl" type="number" min="1000" max="20000" step="500" value={loans} onChange={(e) => setLoans(e.target.value)} /></Field>
          </div>
          {taken && !running && <p className="muted small">An engagement called {demoName.trim()} exists already. Pick another name for a fresh demo.</p>}
          <Btn kind="ghost" disabled={running || taken} onClick={runDemo}>{running ? `Building the demo… ${elapsed}` : "Create demo engagement"}</Btn>
          {demo && <ol className="steps small">{demo.messages.map((m, i) => (
            <li key={i} className={i === demo.messages.length - 1 && running ? "cur" : "done"}>{m}</li>
          ))}</ol>}
          {demo && demo.state === "done" && <Msg tone="ok">Demo ready in {elapsed}. It is open now: see the Overview for the results.</Msg>}
          <Msg tone="err">{demoErr}</Msg>
        </Card>
        {overview && (
          <Card className="grow2">
            <h2>Where files go for {overview.name}</h2>
            <div className="stack">
              {overview.folders.map(([what, path]) => <div key={what} className="row"><span className="grow left"><b>{what}</b><br /><code className="small">{path}</code></span></div>)}
            </div>
          </Card>
        )}
      </div>
    </>
  );
}
