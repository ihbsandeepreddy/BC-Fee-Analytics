import React, { useEffect, useState } from "react";
import { Header, Card, Btn, Badge, Stat, Msg, NeedEngagement, plural } from "../ui.jsx";
import { api, count } from "../api.js";

export default function Readiness({ go, engagement, overview }) {
  const [rows, setRows] = useState(null);
  const [show, setShow] = useState("Received");
  const [err, setErr] = useState("");
  useEffect(() => { if (engagement) api.readiness(engagement).then(setRows).catch((e) => setErr(e.message)); }, [engagement, overview]);
  if (!engagement) return <><Header eyebrow="Step 4" title="Data readiness" /><NeedEngagement go={go} /></>;
  if (!rows) return <><Header eyebrow="Step 4" title="Data readiness" /><Msg tone={err ? "err" : "info"}>{err || "Loading…"}</Msg></>;
  const received = rows.filter((r) => r.received);
  const issues = rows.filter((r) => r.rejected > 0 || r.missing_required || r.warnings > 0 || r.status === "Needs mapping");
  const view = show === "Received" ? received : show === "Not received" ? rows.filter((r) => !r.received) : show === "Issues" ? issues : rows;
  return (
    <>
      <Header eyebrow="Step 4" title="Data readiness">
        <Btn onClick={() => go("run")} disabled={!received.length}>Continue to tests</Btn>
      </Header>
      <div className="grid4">
        <Stat tone="violet" label="Reports received" value={`${received.length} of ${rows.length}`} />
        <Stat label="Rows loaded" value={count(rows.reduce((s, r) => s + r.rows, 0))} />
        <Stat label="Rows rejected" value={count(rows.reduce((s, r) => s + r.rejected, 0))} />
        <Stat tone={issues.length ? "orange" : "white"} label="Reports with issues" value={issues.length} />
      </div>
      <div className="chips" role="group" aria-label="Show">
        {["Received", "Issues", "Not received", "All"].map((f) => <button key={f} className={"chip" + (show === f ? " dark" : "")} aria-pressed={show === f} onClick={() => setShow(f)}>{f}</button>)}
      </div>
      <div className="grid3">
        {view.map((r) => (
          <Card key={r.slug}>
            <div className="between"><b>{r.report}</b><Badge tone={r.status === "Loaded" ? (r.missing_required ? "orange" : "lime") : r.status === "Needs mapping" ? "violet" : "gray"}>{r.status === "Loaded" && r.missing_required ? "Gap" : r.status}</Badge></div>
            <div className="big">{count(r.rows)}</div>
            <div className="muted">rows · {count(r.rejected)} rejected · {plural(r.tapes, "as-on date")}{r.latest_tape ? ` · latest ${r.latest_tape}` : ""}</div>
            {r.duplicate_keys > 0 && <div className="muted">{count(r.duplicate_keys)} rows share a key (DCI-03 reviews them)</div>}
            {r.missing_required && <p className="err">Missing: {r.missing_required}</p>}
            {r.warnings > 0 && <p className="muted small">{plural(r.warnings, "warning")} on the Load data page</p>}
          </Card>
        ))}
      </div>
      {issues.some((r) => r.missing_required) && <Card><b>{plural(issues.filter((r) => r.missing_required).length, "report")} {issues.filter((r) => r.missing_required).length === 1 ? "has" : "have"} missing required columns.</b> <span className="muted">Checks that need a missing report show “Not run, data not received”.</span></Card>}
    </>
  );
}
