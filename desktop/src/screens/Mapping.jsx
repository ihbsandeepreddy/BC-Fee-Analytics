import React, { useEffect, useMemo, useState } from "react";
import { Header, Card, Btn, Badge, Msg, NeedEngagement, Stat } from "../ui.jsx";
import { api } from "../api.js";

const IGNORE = "__ignore__";
const NOTE = {
  exact: ["lime", "Matched"], confirmed: ["lime", "Confirmed"], ignored: ["gray", "Ignored"],
  fuzzy: ["violet", "Suggestion: please confirm"], conflict: ["orange", "Two headers for one column"],
  other_report: ["gray", "Belongs to another report"], unmapped: ["orange", "No match"],
};
// What the header is used as now ("" = nothing chosen yet).
const current = (h) => (["exact", "confirmed", "fuzzy"].includes(h.method) && h.standard ? h.standard : h.method === "ignored" ? IGNORE : "");

export default function Mapping({ go, engagement, overview, refresh }) {
  const [reports, setReports] = useState(null);
  const [slug, setSlug] = useState("");
  const [pick, setPick] = useState({});
  const [only, setOnly] = useState(true);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(["", ""]);
  const load = () => api.mapping(engagement).then((r) => { setReports(r); setSlug((s) => (r.some((x) => x.report === s) ? s : r[0]?.report || "")); }).catch((e) => setMsg(["err", e.message]));
  useEffect(() => { if (engagement) load(); }, [engagement]);
  const rep = useMemo(() => reports?.find((r) => r.report === slug), [reports, slug]);
  useEffect(() => { setPick({}); if (rep) setOnly(rep.to_review > 0); }, [slug, reports]);
  if (!engagement) return <><Header eyebrow="Step 3" title="Column mapping" /><NeedEngagement go={go} /></>;
  if (reports && reports.length === 0) return <><Header eyebrow="Step 3" title="Column mapping" /><Card><b>Nothing loaded yet.</b><div><Btn onClick={() => go("load")}>Go to Load data</Btn></div></Card></>;
  if (!rep) return <><Header eyebrow="Step 3" title="Column mapping" /><Msg tone={msg[0]}>{msg[1] || "Loading…"}</Msg></>;

  const changes = Object.entries(pick).filter(([h, v]) => v !== current(rep.headers.find((x) => x.header === h)) || rep.headers.find((x) => x.header === h).method === "fuzzy");
  const shown = only ? rep.headers.filter((h) => h.review) : rep.headers;
  const save = async () => {
    const updates = Object.fromEntries(changes.filter(([, v]) => v !== "").map(([h, v]) => [h, v === IGNORE ? null : v]));
    if (!Object.keys(updates).length) return setMsg(["info", "No changes to save."]);
    setBusy(true);
    try {
      const recs = await api.saveMapping(engagement, slug, updates);
      setMsg(["ok", `Saved ${Object.keys(updates).length} mapping(s); rebuilt ${recs.length} load(s): ` + recs.map((r) => `${r.tape} ${r.status === "silver" ? "loaded" : "needs mapping"}`).join(", ")]);
      await load(); refresh();
    } catch (e) { setMsg(["err", e.message]); }
    setBusy(false);
  };
  const mapped = rep.headers.filter((h) => ["exact", "confirmed"].includes(h.method)).length;
  return (
    <>
      <Header eyebrow="Step 3" title="Column mapping" step="mapping" go={go}>
        <Btn disabled={busy || changes.length === 0} onClick={save}>{busy ? "Rebuilding…" : `Save mapping and rebuild${changes.length ? ` (${changes.length})` : ""}`}</Btn>
      </Header>
      <Card>
        <div className="between">
          <label className="field grow">Report
            <select value={slug} onChange={(e) => setSlug(e.target.value)}>
              {reports.map((r) => <option key={r.report} value={r.report}>{r.name} ({r.to_review} to review{r.needs_mapping ? " · needs mapping" : ""})</option>)}
            </select>
          </label>
        </div>
        <p className="muted">Latest file: {rep.file} (as on {rep.tape}). Choose the standard column for each client header, or ignore it. Saving applies to every loaded file of this report. Key columns: {rep.key_columns.join(", ")}.</p>
      </Card>
      <div className="grid4">
        <Stat label="Headers in the file" value={rep.headers.length} />
        <Stat tone="lime" label="Mapped to standard columns" value={mapped} />
        <Stat tone={rep.to_review ? "violet" : "white"} label="To review" value={rep.to_review} />
        <Stat label="Standard columns not in the file" value={rep.not_in_file.length} />
      </div>
      <Msg tone={msg[0]}>{msg[1]}</Msg>
      {rep.missing_required.length > 0 && <Msg tone="err">Required columns not found: {rep.missing_required.join(", ")}</Msg>}
      <Card>
        <div className="between">
          <h2>{only ? "Headers to review" : "All headers in the file"}</h2>
          {rep.headers.some((h) => h.method === "fuzzy") && <Btn kind="ghost" onClick={() => setPick({ ...pick, ...Object.fromEntries(rep.headers.filter((h) => h.method === "fuzzy").map((h) => [h.header, h.standard])) })}>Accept all suggestions</Btn>}
          <label className="check small"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} />Show only headers to review</label>
        </div>
        {rep.to_review === 0 && <p className="muted">Every header of this report is mapped. You can still change any of them.</p>}
        {shown.length === 0 && only && <p className="muted">Nothing to review. Untick the box to see every header.</p>}
        <div className="stack">
          {shown.map((h) => {
            const [tone, note] = NOTE[h.method] || ["gray", h.method];
            const val = pick[h.header] ?? current(h);
            return (
              <div className="row" key={h.header}>
                <span className="grow left"><span className="muted small">Header in file</span><br /><b>{h.header}</b></span>
                <Badge tone={tone}>{note}{h.method === "fuzzy" && h.score ? ` (${Math.round(h.score * 100)}%)` : ""}</Badge>
                <select aria-label={"Map " + h.header} value={val} onChange={(e) => setPick({ ...pick, [h.header]: e.target.value })}>
                  <option value="">Choose a column…</option>
                  <option value={IGNORE}>(ignore this column)</option>
                  {rep.columns.map((c) => <option key={c.name} value={c.name}>{c.name} · {c.type}{c.required !== "N" ? " · required" : ""}</option>)}
                </select>
              </div>
            );
          })}
        </div>
        {rep.not_in_file.length > 0 && <details><summary className="muted">Standard columns of {rep.name} not in this file ({rep.not_in_file.length})</summary><p className="small">{rep.not_in_file.join(", ")}</p></details>}
      </Card>
      {overview?.steps.mapping && <div><Btn kind="ghost" onClick={() => go("readiness")}>Next: Data readiness</Btn></div>}
    </>
  );
}
