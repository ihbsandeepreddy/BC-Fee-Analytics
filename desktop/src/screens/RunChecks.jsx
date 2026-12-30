import React, { useEffect, useMemo, useState } from "react";
import { Header, Card, Btn, Badge, Field, Msg, NeedEngagement, Stat } from "../ui.jsx";
import { api, waitJob, money, count, ist } from "../api.js";

const TONE = { "Run, no exceptions": "lime", Reviewed: "lime", "Run, exceptions to review": "orange", "Run failed": "orange", "Not run, data not received": "gray", "Not started": "gray" };

export default function RunChecks({ go, engagement, overview, refresh, runId, setRunId, state, openExceptions }) {
  const [sheets, setSheets] = useState(["a4a", "a4b"]);
  const [ps, setPs] = useState("");
  const [pe, setPe] = useState("");
  const [job, setJob] = useState(state?.busy?.kind === "Run tests" ? state.busy : null);
  const [err, setErr] = useState("");
  const [data, setData] = useState(null);
  const [group, setGroup] = useState("");
  const [status, setStatus] = useState("");
  const [text, setText] = useState("");
  const [open, setOpen] = useState(null); // the check whose procedure is shown
  const [cats, setCats] = useState([]); // category columns of the loaded files
  const [cfg, setCfg] = useState(null); // saved analytics settings
  useEffect(() => {
    setCfg(null); setCats([]);
    if (engagement) api.categories(engagement).then(setCats).catch(() => {});
    if (engagement) api.settings(engagement).then((d) => { setCfg(d); setPs(d.settings.review.period_start || ""); setPe(d.settings.review.period_end || ""); }).catch(() => {});
  }, [engagement]);
  useEffect(() => { setData(null); if (engagement && runId) api.checks(engagement, runId).then(setData).catch((e) => setErr(e.message)); }, [engagement, runId, overview]);
  const groups = useMemo(() => [...new Set((data?.checks || []).map((c) => c.group))], [data]);
  const statuses = useMemo(() => [...new Set((data?.checks || []).map((c) => c.status))], [data]);
  if (!engagement) return <><Header eyebrow="Step 7" title="Run tests" /><NeedEngagement go={go} /></>;

  const running = job && job.state === "running";
  const start = async () => {
    setErr("");
    try {
      const j = await waitJob(await api.runChecks(engagement, { sheets, period_start: ps, period_end: pe }), setJob);
      const o = await refresh();
      setRunId(j.result.run_id || o?.latest_run);
    } catch (e) { setErr(e.message); }
  };
  const pct = job && job.total ? Math.round((job.done / job.total) * 100) : 0;
  const t = text.toLowerCase();
  const all = data?.checks || [];
  const withEx = all.filter((c) => c.exceptions > 0);
  const kpi = {
    ran: all.filter((c) => c.status.startsWith("Run") || c.status === "Reviewed").length,
    withEx: withEx.length,
    open: all.reduce((s, c) => s + (Number(c.open) || 0), 0),
    high: all.reduce((s, c) => s + (Number(c.high) || 0), 0),
    total: all.reduce((s, c) => s + (Number(c.exceptions) || 0), 0),
    notRun: all.filter((c) => c.status.startsWith("Not run")).length,
  };
  const rows = (data?.checks || []).filter((c) => (!group || c.group === group) && (!status || c.status === status) && (!t || c.ref.toLowerCase().includes(t) || c.title.toLowerCase().includes(t)));
  return (
    <>
      <Header eyebrow="Step 7" title="Run tests" step="run" go={go}>
        <Btn disabled={running || !overview?.steps.readiness || !sheets.length} onClick={start}>{running ? "Running…" : "Run tests"}</Btn>
      </Header>
      <Card>
        <div className="grid4">
          <div className="field"><span className="label">Programs</span>
            <div className="chips">{[["a4a", "Basic Analytics"], ["a4b", "Fraud Risk Analytics"]].map(([s, label]) => <button key={s} disabled={state?.catalog?.[s]?.implemented === 0} title={state?.catalog?.[s]?.implemented === 0 ? "None of these tests are built yet" : undefined} className={"chip" + (sheets.includes(s) ? " on" : "")} aria-pressed={sheets.includes(s)} onClick={() => setSheets(sheets.includes(s) ? sheets.filter((x) => x !== s) : [...sheets, s])}>{label} · {state?.catalog?.[s]?.implemented ?? "…"}{state?.catalog?.[s]?.implemented === 0 ? ` of ${state.catalog[s].total} built` : ""}</button>)}</div>
          </div>
          <Field id="ps" label="Period start (blank = financial year)"><input id="ps" type="date" value={ps} onChange={(e) => setPs(e.target.value)} /></Field>
          <Field id="pe" label="Period end (blank = financial year)"><input id="pe" type="date" value={pe} onChange={(e) => setPe(e.target.value)} /></Field>
          {overview && overview.runs.length > 0 && (
            <Field id="run" label="Run to show">
              <select id="run" value={runId || ""} onChange={(e) => setRunId(e.target.value)}>
                {overview.runs.map((r) => <option key={r.run_id} value={r.run_id}>{ist(r.created_at)} · {r.period_end || ""} · {r.checks} tests</option>)}
              </select>
            </Field>
          )}
        </div>
        {cats.some((c) => c.todo) && <div className="between"><Msg tone="info">Some categories in your files have no standard category yet ({cats.filter((c) => c.todo).map((c) => `${c.heading}: ${c.todo}`).join(", ")}). Tests that need them are not run{cats.some((c) => c.todo && c.column === "product_type") ? ", and those loans are charged as other loan products (F7)" : ""}.</Msg><Btn kind="ghost" onClick={() => go("mapping")}>Map categories</Btn></div>}
        {cfg && (
          <div className="inline small">
            <span className="muted">Settings for this run:</span>
            <span className="badge violet">Threshold {money(cfg.settings.threshold)}</span>
            <span className="badge gray">FY {cfg.settings.fy_start} to {cfg.settings.fy_end}</span>
            <span className="badge gray">{cfg.settings.holidays.length} bank holidays</span>
            <span className="badge gray">{cfg.parameters.filter((p) => p.value !== null && p.value !== undefined).length} test parameters set for this client</span>
            <button className="link" onClick={() => go("settings")}>Edit settings</button>
          </div>
        )}
        {overview && !overview.steps.readiness && (
          state?.busy && state.busy.kind !== "Run tests" ? <Msg tone="info">Your file is still being prepared ({state.busy.kind}{state.busy.percent != null ? `, ${state.busy.percent}%` : ""}). Run tests opens when it finishes.</Msg>
          : overview.needs_mapping.length > 0 ? <div className="between"><Msg tone="info">Your file is loaded, but the tests cannot read it yet. One step is left: on Column mapping, check the headings and press Save mapping and rebuild.</Msg><Btn onClick={() => go("mapping")}>Open Column mapping</Btn></div>
          : <p className="muted">Load at least one report before running the tests.</p>
        )}
        {job && (
          <>
            <div className="between"><span>{running ? `${job.done} of ${job.total} tests · running ${job.current}` : job.state === "done" ? "Run finished" : "Run failed"}</span><span className="muted">{pct}%</span></div>
            <div className={"bar" + (running ? " run" : "")} role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}><div style={{ width: (job.state === "done" ? 100 : pct) + "%" }} /></div>
            {job.state === "done" && job.result && <p className="muted small">{Object.entries(job.result.by_status).map(([k, v]) => `${k}: ${v}`).join(" · ")}</p>}
          </>
        )}
        <Msg tone="err">{err}</Msg>
      </Card>
      {!data && runId && !err && <Msg>Loading the results of this run…</Msg>}
      {data && (
        <div className="grid4">
          <Stat tone="violet" label="Tests run" value={count(kpi.ran)} sub={kpi.notRun ? `${count(kpi.notRun)} not run: data not received` : `of ${count(all.length)} in this run`} />
          <Stat tone={kpi.withEx ? "orange" : "lime"} label="Tests with exceptions" value={count(kpi.withEx)} sub={`${count(kpi.ran - kpi.withEx)} clean`} />
          <Stat label="Open exceptions" value={count(kpi.open)} sub={`of ${count(kpi.total)} raised in this run`} />
          <Stat tone={kpi.high ? "orange" : "white"} label="High severity" value={count(kpi.high)} sub="Exceptions to look at first" />
        </div>
      )}
      {data && (
        <Card>
          <div className="between"><h2>Results by test</h2><span className="muted">{rows.length} of {data.checks.length}</span></div>
          <p className="muted small">Period {data.manifest.period_start} to {data.manifest.period_end} · as on {data.manifest.as_on_date} · code {data.manifest.code_version}. Click a test to see its procedure and open its exceptions.</p>
          <div className="grid4">
            <select aria-label="Type of analytics" value={group} onChange={(e) => setGroup(e.target.value)}><option value="">All types of analytics</option>{groups.map((g) => <option key={g}>{g}</option>)}</select>
            <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All statuses</option>{statuses.map((g) => <option key={g}>{g}</option>)}</select>
            <input aria-label="Search" value={text} onChange={(e) => setText(e.target.value)} placeholder="Search ref or title" />
          </div>
          <div className="table-wrap"><table>
            <thead><tr><th>Ref</th><th>Test</th><th>Status</th><th className="r">Population</th><th className="r">Exceptions</th><th className="r">High</th><th className="r">Open</th><th className="r">Amount at risk</th><th>Message</th></tr></thead>
            <tbody>{rows.map((c) => (
              <React.Fragment key={c.ref}>
                <tr className={"click" + (open === c.ref ? " on" : "")} tabIndex={0} aria-expanded={open === c.ref}
                  onClick={() => setOpen(open === c.ref ? null : c.ref)} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), setOpen(open === c.ref ? null : c.ref))}>
                  <td><b>{c.ref}</b></td><td>{c.title}<br /><span className="muted small">{c.group}</span></td><td><Badge tone={TONE[c.status] || "gray"}>{c.status}</Badge></td>
                  <td className="r">{count(c.population)}</td><td className="r">{count(c.exceptions)}</td><td className="r">{count(c.high)}</td><td className="r">{count(c.open)}</td><td className="r">{money(c.amount_at_risk)}</td><td className="small muted">{(c.message || "").split("\n")[0].slice(0, 140)}</td></tr>
                {open === c.ref && (
                  <tr className="detail"><td colSpan={9}>
                    <div className="stack">
                      {c.procedure && <div><span className="label">Analytical procedure</span><p className="small" style={{ margin: "4px 0 0" }}>{c.procedure}</p></div>}
                      {c.message && (c.message.includes("\n") ? <pre className="small muted">{c.message}</pre> : <p className="small" style={{ margin: "4px 0 0" }}>{c.message}</p>)}
                      {c.exceptions > 0 && <div><Btn kind="ghost" onClick={() => openExceptions(c.ref)}>Review {count(c.exceptions)} exception{c.exceptions === 1 ? "" : "s"} of {c.ref}</Btn></div>}
                    </div>
                  </td></tr>
                )}
              </React.Fragment>
            ))}</tbody>
          </table></div>
        </Card>
      )}
    </>
  );
}
