import React, { useEffect, useState } from "react";
import { Header, Card, Btn, Badge, Msg, NeedEngagement, CategoryGap } from "../ui.jsx";
import { api, ist, waitJob } from "../api.js";

export default function Outputs({ go, engagement, runId, overview, refresh }) {
  const [list, setList] = useState([]);
  const [busy, setBusy] = useState("");
  const [job, setJob] = useState(null);
  const [msg, setMsg] = useState(["", ""]);
  // An export started before this screen was left goes on: show it again.
  useEffect(() => { api.state().then((s) => { if (s.busy?.kind === "Write outputs" && s.busy.engagement === engagement) follow("running", async () => s.busy); }).catch(() => {}); }, [engagement]);
  const load = () => api.exports(engagement).then(setList).catch((e) => setMsg(["err", e.message]));
  useEffect(() => { if (engagement) load(); }, [engagement]);
  if (!engagement) return <><Header eyebrow="Step 11" title="Outputs" /><NeedEngagement go={go} /></>;

  const make = (kind) => follow(kind, () => api.exportRun(engagement, kind, runId));
  const follow = async (kind, begin) => {
    setBusy(kind); setMsg(["", ""]);
    try {
      const { result: r } = await waitJob(await begin(), setJob);
      setMsg(["ok", `Saved ${r.file} in ${r.folder}`]);
      await load(); refresh();
    } catch (e) { setMsg(["err", e.message]); }
    setBusy(""); setJob(null);
  };
  const download = async (f) => {
    try {
      const blob = await api.download(engagement, f.path);
      if (window.showSaveFilePicker) {
        // A real Save As dialog: the app window has no download bar to show a download.
        let handle;
        try {
          const ext = f.file.slice(f.file.lastIndexOf("."));
          handle = await window.showSaveFilePicker({ suggestedName: f.file, types: [{ description: f.kind, accept: { [blob.type || "application/octet-stream"]: [ext] } }] });
        } catch (e) { if (e.name === "AbortError") return; throw e; }
        const w = await handle.createWritable();
        await w.write(blob); await w.close();
        setMsg(["ok", `Saved a copy as ${handle.name}.`]);
        return;
      }
      const url = URL.createObjectURL(blob);
      const a = Object.assign(document.createElement("a"), { href: url, download: f.file });
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      setMsg(["ok", `Downloaded ${f.file} to your Downloads folder.`]);
    } catch (e) { setMsg(["err", e.message]); }
  };
  const open = async (f, reveal) => {
    try { await api.openExport(engagement, f.path, reveal); setMsg(["ok", reveal ? `Showing ${f.file} in its folder.` : `Opening ${f.file}…`]); }
    catch (e) { setMsg(["err", e.message]); }
  };
  const run = overview?.runs.find((r) => r.run_id === runId);
  const runLabel = (id) => ist(overview?.runs.find((r) => r.run_id === id)?.created_at) || "an earlier run";
  const mine = list.filter((f) => f.run_id === runId);
  const older = list.filter((f) => f.run_id !== runId);
  const Row = (f) => (
    <div className="row export-row" key={f.path}>
      <span className="grow left export-meta"><b>{f.kind}</b><span className="muted small export-file" title={f.file}>{f.file}</span><span className="muted small">{ist(f.modified)} · {f.size_kb.toLocaleString("en-IN")} KB</span></span>
      <span className="export-actions">
        <Btn kind="small ghost" onClick={() => open(f, false)}>{f.folder ? "Open folder" : "Open"}</Btn>
        {!f.folder && <Btn kind="small ghost" onClick={() => open(f, true)}>Show in folder</Btn>}
        {!f.folder && <Btn kind="small ghost" onClick={() => download(f)}>Save a copy…</Btn>}
      </span>
    </div>
  );
  return (
    <>
      <Header eyebrow="Step 11" title="Outputs" sub="Export the analytics workbook (Excel with CSV lists) and the PDF summary for the run." />
      <Msg tone={msg[0]}>{msg[1]}</Msg>
      {job && <Card><div className="between"><b>{job.stage || "Preparing"}</b><b>{job.percent}%</b></div>
        <div className="bar run" role="progressbar" aria-label="Writing outputs" aria-valuenow={job.percent} aria-valuemin={0} aria-valuemax={100}><div style={{ width: job.percent + "%" }} /></div>
        <p className="muted small">{Math.floor(job.seconds / 60)} min {job.seconds % 60} s so far. You can leave this screen: the writing goes on. Keep the app open.</p></Card>}
      <CategoryGap engagement={engagement} go={go} version={overview} stale={run?.categories_changed} files={run?.files_changed} />
      <div className="split">
        <Card className="grow1">
          <h2>Export</h2>
          {runId ? <p className="muted">For the run of {ist(run?.created_at)}. Files go to the engagement’s exports folder and are never overwritten.</p>
            : <p className="muted">No test run yet: run the tests first.</p>}
          <ul className="small muted" style={{ margin: 0, paddingLeft: 18, lineHeight: 1.7 }}>
            <li><b>Workbook:</b> how to use, summary (by type of analytics and by fee F1 to F9), <b>MIS and Charts</b>, the Basic Analytics and Fraud Risk Analytics sheets in your 15 columns (with sign-offs), exception register, an index of the exception files, BC fee schedule and computation, input reports, high-risk samples and customers, control totals (each report agreed to the CT file by month), data profile, review and sign-off, and the configuration used.</li>
            <li><b>Exception files</b> (CSV, in a folder beside the workbook): <b>1 By report</b>, one file per client report for the tests that read only that report, with every column of the record; <b>2 By test</b>, one file per other test; <b>3 Duplicates</b>, one file per report; <b>4 Reconciliations</b>, one file per CRC-01 reconciliation. Each row leads with the account / LAN, the date that sets its period, customer name and ID, branch and product.</li>
            <li><b>PDF summary:</b> the fee recompute, results by type and the portfolio at the period end, for the file.</li>
          </ul>
          <div className="stack">
            <Btn disabled={!!busy || !runId} onClick={() => make("xlsx")}>{busy === "xlsx" ? "Writing…" : "Analytics workbook (Excel + CSV)"}</Btn>
            <Btn kind="ghost" disabled={!!busy || !runId} onClick={() => make("pdf")}>{busy === "pdf" ? "Writing…" : "PDF summary"}</Btn>
          </div>
        </Card>
        <Card className="grow2">
          <h2>Exports</h2>
          {overview && <p className="muted small">Folder: <code>{overview.root}{overview.root.includes("\\") ? "\\" : "/"}exports</code></p>}
          {list.length === 0 && <p className="muted">Nothing exported yet.</p>}
          {runId && list.length > 0 && <div className="label">This run{run ? ` (${ist(run.created_at)})` : ""}</div>}
          {runId && list.length > 0 && mine.length === 0 && <p className="muted small">Nothing exported for this run yet: use the buttons on the left.</p>}
          <div className="stack">{mine.map(Row)}</div>
          {older.length > 0 && (
            <details open={!runId}><summary className="muted">{older.length} file{older.length === 1 ? "" : "s"} from earlier runs</summary>
              <div className="stack" style={{ marginTop: 8 }}>{older.map((f) => <React.Fragment key={f.path}><div className="muted small">{runLabel(f.run_id)}</div>{Row(f)}</React.Fragment>)}</div>
            </details>
          )}
        </Card>
      </div>
    </>
  );
}
