import React, { useEffect, useMemo, useState } from "react";
import { Header, Card, Btn, Badge, Msg, NeedEngagement, Stat } from "../ui.jsx";
import Categories from "./Categories.jsx";
import { api, waitJob, count, dmy, ist } from "../api.js";

const IGNORE = "__ignore__";
const NOTE = {
  exact: ["violet", "Matched: please confirm"], confirmed: ["lime", "Confirmed"], ignored: ["gray", "Ignored"],
  fuzzy: ["violet", "Suggestion: please confirm"], conflict: ["orange", "Two headers for one column"],
  other_report: ["gray", "Belongs to another report"], unmapped: ["orange", "No match"],
};
// What the header is used as now ("" = nothing chosen yet).
// One heading per standard column: the closest, and never a column that already has one.
const acceptable = (headers) => {
  const taken = new Set(headers.filter((h) => ["exact", "confirmed"].includes(h.method)).map((h) => h.standard));
  const out = {};
  for (const h of headers.filter((x) => x.method === "fuzzy").sort((a, b) => (b.score || 0) - (a.score || 0))) {
    if (taken.has(h.standard)) continue;
    taken.add(h.standard);
    out[h.header] = h.standard;
  }
  return out;
};
const settled = (h) => ["confirmed", "ignored"].includes(h.method);
const current = (h) => (["exact", "confirmed", "fuzzy"].includes(h.method) && h.standard ? h.standard : h.method === "ignored" ? IGNORE : "");

export default function Mapping({ go, engagement, overview, refresh, piiKey }) {
  const [reports, setReports] = useState(null);
  const [slug, setSlug] = useState("");
  const [fileId, setFileId] = useState(""); // the file shown: each has its own headings
  const [pick, setPick] = useState({});
  const [only, setOnly] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cats, setCats] = useState([]); // category columns of the loaded files
  const [showCats, setShowCats] = useState(false);
  const [job, setJob] = useState(null);
  const [msg, setMsg] = useState(["", ""]);
  const load = () => api.mapping(engagement).then((r) => { setReports(r); setSlug((s) => (r.some((x) => x.report === s) ? s : r[0]?.report || "")); }).catch((e) => setMsg(["err", e.message]));
  useEffect(() => { if (engagement) load(); }, [engagement]);
  useEffect(() => { if (engagement && reports) api.categories(engagement).then(setCats).catch(() => setCats([])); }, [engagement, reports]);
  const todo = cats.reduce((s, c) => s + c.todo, 0);
  // The file chosen, else the newest one still to confirm. Files are listed newest first.
  const rep = useMemo(() => {
    const r = reports?.find((x) => x.report === slug);
    if (!r) return undefined;
    const f = r.files.find((x) => x.load_id === fileId) || r.files.find((x) => !x.checked_at) || r.files[0];
    return { ...r, ...f };
  }, [reports, slug, fileId]);
  useEffect(() => { setPick({}); }, [slug, reports, rep?.load_id]);
  if (!engagement) return <><Header eyebrow="Step 3" title="Column mapping" /><NeedEngagement go={go} /></>;
  if (reports && reports.length === 0) return <><Header eyebrow="Step 3" title="Column mapping" /><Card><b>Nothing loaded yet.</b><div><Btn onClick={() => go("load")}>Go to Load data</Btn></div></Card></>;
  if (!rep) return <><Header eyebrow="Step 3" title="Column mapping" /><Msg tone={msg[0]}>{msg[1] || "Loading…"}</Msg></>;

  // A matched heading that is picked as it stands is the auditor confirming it.
  const changes = Object.entries(pick).filter(([h, v]) => { const x = rep.headers.find((y) => y.header === h); return v !== "" && (v !== current(x) || x.method !== "confirmed"); });
  const shown = only ? rep.headers.filter((h) => !settled(h)) : rep.headers;
  const about = Object.fromEntries(rep.columns.map((c) => [c.name, c.about]));
  const waiting = rep.headers.filter((h) => h.method === "exact" && !(h.header in pick));
  const toggle = (h) => { const { [h.header]: was, ...rest } = pick; setPick(was === undefined ? { ...pick, [h.header]: h.standard } : rest); };
  // A rebuild takes minutes on a full file: offered only where it changes the data.
  const fills = rep.no_key.length > 0 && !!piiKey;
  // Headings with no column chosen yet, after what is picked on the screen.
  const open = rep.headers.filter((h) => h.review && !pick[h.header]);
  const save = async (all) => {
    const picked = all ? [...waiting.map((h) => [h.header, h.standard]), ...changes] : changes;
    const updates = Object.fromEntries(picked.filter(([, v]) => v !== "").map(([h, v]) => [h, v === IGNORE ? null : v]));
    if (!all && !Object.keys(updates).length && !rep.rebuild && !fills) return setMsg(["info", "No changes to save."]);
    setBusy(true);
    try {
      const done = await waitJob(await api.saveMapping(engagement, slug, updates, all ? rep.load_id : undefined), setJob);
      const recs = done.result;
      const n = Object.keys(updates).length;
      setFileId(rep.load_id);
      setMsg(["ok", all ? `Columns of ${rep.file} confirmed.` : `${n ? `Saved ${n} mapping(s); rebuilt` : "Rebuilt"} ${recs.length} load(s): ` + recs.map((r) => `${r.tape} ${r.status === "silver" ? "loaded" : "needs mapping"}`).join(", ")]);
      await load(); refresh();
    } catch (e) { setMsg(["err", e.message]); }
    setBusy(false); setJob(null);
  };
  const mapped = rep.headers.filter((h) => ["exact", "confirmed"].includes(h.method)).length;
  return (
    <>
      <Header eyebrow="Step 3" title="Column mapping" step="mapping" go={go}>
        <Btn disabled={busy || (changes.length === 0 && !rep.rebuild && !fills)} onClick={() => save(false)}>{busy ? `Rebuilding… ${job?.percent ?? 0}%` : `Save mapping and rebuild${changes.length ? ` (${changes.length})` : ""}`}</Btn>
      </Header>
      <Card>
        <div className="between">
          <label className="field grow">Report
            <select value={slug} onChange={(e) => setSlug(e.target.value)}>
              {reports.map((r) => <option key={r.report} value={r.report}>{r.name} ({r.to_review} to review{r.needs_mapping ? " · needs mapping" : ""})</option>)}
            </select>
          </label>
          <label className="field grow">File
            <select value={rep.load_id} onChange={(e) => setFileId(e.target.value)}>
              {rep.files.map((f) => <option key={f.load_id} value={f.load_id}>{f.file} · as on {dmy(f.tape)} · {f.checked_at ? "confirmed" : "not confirmed yet"}</option>)}
            </select>
          </label>
        </div>
        <div className="between">
          <div className="grow left"><b>{rep.checked_at ? `You confirmed the columns of ${rep.file} on ${ist(rep.checked_at)}.` : `The columns of ${rep.file} are not confirmed yet.`}</b>
            {rep.previous && <p className="muted small" style={{ margin: "4px 0 0" }}>{!rep.previous.new.length && !rep.previous.gone.length ? `It has the same ${rep.headers.length} headings as ${rep.previous.file} (as on ${dmy(rep.previous.tape)}), so the columns you confirmed there were used here too.`
              : `Compared with ${rep.previous.file} (as on ${dmy(rep.previous.tape)}): ${[rep.previous.new.length && `new headings: ${rep.previous.new.join(", ")}`, rep.previous.gone.length && `headings not in this file: ${rep.previous.gone.join(", ")}`].filter(Boolean).join("; ")}. The other headings use the columns you confirmed before.`}</p>}
            {!rep.checked_at && open.length > 0 && <p className="muted small" style={{ margin: "4px 0 0" }}>First choose a column for, or ignore: {open.map((h) => h.header).join(", ")}.</p>}</div>
          {!rep.checked_at && <Btn disabled={busy || open.length > 0} onClick={() => save(true)}>Confirm the columns of this file</Btn>}
        </div>
        <p className="muted">Check the examples of this file below. Choose the standard column for each client header, or ignore it. A change applies to the same heading in every loaded file of this report. Key columns: {rep.key_columns.join(", ")}.</p>
      </Card>
      <div className="grid4">
        <Stat label="Headers in the file" value={rep.headers.length} />
        <Stat label="Mapped to standard columns" value={mapped} />
        <Stat tone="lime" label="Confirmed by you" value={rep.headers.filter(settled).length} />
        <Stat tone={rep.to_review ? "violet" : "white"} label="Not mapped or to choose" value={rep.to_review} />
      </div>
      {job && <Card><div className="between"><b>{job.state === "queued" ? "Waiting for the task before it" : `Rebuilding ${job.current || rep.file}`}</b><b>{job.percent}%</b></div>
        <div className="bar run" role="progressbar" aria-label="Rebuilding" aria-valuenow={job.percent} aria-valuemin={0} aria-valuemax={100}><div style={{ width: job.percent + "%" }} /></div>
        <p className="muted small">{job.stage || "Preparing"}. You can leave this screen: the rebuild goes on.</p></Card>}
      <Msg tone={msg[0]}>{msg[1]}</Msg>
      {rep.no_key.length > 0 && <Msg tone="info">Loaded without the PII key, so {rep.no_key.join(", ")} is blank. Everything else works. To fill it, enter the key on Load data and rebuild here.</Msg>}
      {rep.rebuild && !busy && <Msg tone="info">The engine now recognises more columns of this file than when it was loaded. Check the list below, then press Save mapping and rebuild. The file does not need to be loaded again.</Msg>}
      {rep.missing_required.length > 0 && <Msg tone="err">Required columns not found: {rep.missing_required.join(", ")}</Msg>}
      {cats.length > 0 && <Card>
        <div className="between"><div><h2>Categories in your files</h2><p className="muted" style={{ margin: "4px 0 0" }}>{todo ? `${count(todo)} categories have no standard category yet: ${cats.filter((c) => c.todo).map((c) => c.heading).join(", ")}. The tests that need them wait for you.` : "Every category has a standard category. You can change any of them."}</p></div>
          <Btn onClick={() => setShowCats(true)}>Map categories{todo ? ` (${count(todo)})` : ""}</Btn></div>
      </Card>}
      {showCats && <Categories engagement={engagement} data={cats} onClose={() => setShowCats(false)} onSaved={(r) => { setCats(r); setShowCats(false); setMsg(["ok", "Categories saved. The fee and the tests now use them."]); refresh(); }} />}
      <Card>
        <div className="between">
          <h2>{only ? "Headers you have not confirmed" : "All headers in the file"}</h2>
          {rep.headers.some((h) => acceptable(rep.headers)[h.header]) && <Btn kind="ghost" onClick={() => setPick({ ...pick, ...acceptable(rep.headers) })}>Accept all suggestions</Btn>}
          {waiting.length > 0 && <Btn kind="ghost" onClick={() => setPick({ ...pick, ...Object.fromEntries(waiting.map((h) => [h.header, h.standard])) })}>Confirm all {waiting.length} matched</Btn>}
          <label className="check small"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} />Show only what I have not confirmed</label>
        </div>
        <p className="muted small">Check each column against its examples (the first rows of the file). Press Confirm if it is right, or choose another column, then save. Tests already use the matched columns; confirming records that you checked them.</p>
        {shown.length === 0 && only && <p className="muted">You have confirmed every header. Untick the box to see them.</p>}
        <div className="stack">
          {shown.map((h) => {
            const [tone, note] = NOTE[h.method] || ["gray", h.method];
            // A suggestion for a column that another heading already fills: nothing is preset.
            const by = h.method === "fuzzy" && rep.headers.find((x) => ["exact", "confirmed"].includes(x.method) && x.standard === h.standard);
            const val = pick[h.header] ?? (by ? "" : current(h));
            const ticked = h.method === "exact" && pick[h.header] === h.standard;
            return (
              <div className="row" key={h.header}>
                <span className="grow left"><span className="muted small">Header in file</span><br /><b>{h.header}</b>{by && <><br /><span className="muted small">Could be {h.standard}, which {by.header} already fills. Choose it to use {h.header} instead, or ignore it.</span></>}
                  {h.samples.length > 0 && <><br /><span className="muted small">Examples: {h.samples.join(" · ")}</span></>}
                  {val && about[val] && <><br /><span className="muted small">{val}: {about[val]}</span></>}</span>
                <Badge tone={ticked ? "lime" : tone}>{ticked ? "Confirmed, not saved yet" : note}{h.method === "fuzzy" && h.score ? ` (${Math.round(h.score * 100)}%)` : ""}</Badge>
                <select aria-label={"Map " + h.header} value={val} onChange={(e) => setPick({ ...pick, [h.header]: e.target.value })}>
                  <option value="">Choose a column…</option>
                  <option value={IGNORE}>(ignore this column)</option>
                  {rep.columns.map((c) => <option key={c.name} value={c.name}>{c.name} · {c.type}{c.required !== "N" ? " · required" : ""}</option>)}
                </select>
                {h.method === "exact" && <Btn kind="ghost" onClick={() => toggle(h)}>{ticked ? "Undo" : "Confirm"}</Btn>}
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
