import React, { useEffect, useMemo, useState } from "react";
import { Header, Card, Btn, Badge, Msg, NeedEngagement, Stat } from "../ui.jsx";
import Categories from "./Categories.jsx";
import { api, waitJob, count, dmy, ist } from "../api.js";

const IGNORE = "__ignore__";
const NOTE = {
  exact: ["violet", "Matched: please confirm"], confirmed: ["lime", "Confirmed"], ignored: ["gray", "Ignored"],
  carried: ["violet", "As in your other files: please confirm"],
  fuzzy: ["violet", "Suggestion: please confirm"], conflict: ["orange", "Two headers for one column"],
  other_report: ["gray", "Belongs to another report"], unmapped: ["orange", "No match"],
};
const IN_USE = ["exact", "confirmed", "carried"];
// Used already, but not confirmed for this file yet.
const toConfirm = (h) => ["exact", "carried"].includes(h.method);
// What the header is used as now ("" = nothing chosen yet).
// One heading per standard column: the closest, and never a column that already has one.
const acceptable = (headers) => {
  const taken = new Set(headers.filter((h) => IN_USE.includes(h.method)).map((h) => h.standard));
  const out = {};
  for (const h of headers.filter((x) => x.method === "fuzzy").sort((a, b) => (b.score || 0) - (a.score || 0))) {
    if (taken.has(h.standard)) continue;
    taken.add(h.standard);
    out[h.header] = h.standard;
  }
  return out;
};
const month = (f) => new Date(f.tape + "T00:00:00").toLocaleDateString("en-GB", { month: "short", year: "numeric" });
const settled = (h) => ["confirmed", "ignored"].includes(h.method);
const current = (h) => ([...IN_USE, "fuzzy"].includes(h.method) && h.standard ? h.standard : ["ignored", "carried"].includes(h.method) ? IGNORE : "");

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
  // A file loaded meanwhile appears by itself.
  useEffect(() => { if (engagement) load(); }, [engagement, overview?.loads]);
  useEffect(() => { if (engagement && reports) api.categories(engagement).then(setCats).catch(() => setCats([])); }, [engagement, reports]);
  const todo = cats.reduce((s, c) => s + c.todo, 0);
  // The file chosen, else the newest one still to confirm. Files are listed newest first.
  const rep = useMemo(() => {
    const r = reports?.find((x) => x.report === slug);
    if (!r) return undefined;
    const f = r.files.find((x) => x.load_id === fileId) || r.files.find((x) => !x.checked_at) || r.files[0];
    return { ...r, ...f };
  }, [reports, slug, fileId]);
  useEffect(() => { setPick({}); }, [slug, rep?.load_id]);
  // Choices not saved yet stay with their file when another file arrives.
  useEffect(() => { if (rep && Object.keys(pick).length) setFileId(rep.load_id); }, [pick]);
  if (!engagement) return <><Header eyebrow="Step 3" title="Column mapping" /><NeedEngagement go={go} /></>;
  if (reports && reports.length === 0) return <><Header eyebrow="Step 3" title="Column mapping" /><Card><b>Nothing loaded yet.</b><div><Btn onClick={() => go("load")}>Go to Load data</Btn></div></Card></>;
  if (!rep) return <><Header eyebrow="Step 3" title="Column mapping" /><Msg tone={msg[0]}>{msg[1] || "Loading…"}</Msg></>;

  // A matched heading that is picked as it stands is the auditor confirming it.
  const changes = Object.entries(pick).filter(([h, v]) => { const x = rep.headers.find((y) => y.header === h); return v !== "" && x && (v !== current(x) || !settled(x)); });
  const shown = only ? rep.headers.filter((h) => !settled(h)) : rep.headers;
  const about = Object.fromEntries(rep.columns.map((c) => [c.name, c.about]));
  const waiting = rep.headers.filter((h) => toConfirm(h) && !(h.header in pick));
  const toggle = (h) => { const { [h.header]: was, ...rest } = pick; setPick(was === undefined ? { ...pick, [h.header]: current(h) } : rest); };
  // Headings with no column chosen yet, after what is picked on the screen.
  const open = rep.headers.filter((h) => h.review && !pick[h.header]);
  const save = async (all) => {
    const updates = Object.fromEntries(changes.filter(([, v]) => v !== "").map(([h, v]) => [h, v === IGNORE ? null : v]));
    const n = Object.keys(updates).length;
    setBusy(true); setMsg(["", ""]);
    try {
      const done = await waitJob(await api.saveMapping(engagement, slug, updates, { load_id: rep.load_id, confirm: all, force: !all && !n }), setJob);
      const bad = done.result.filter((x) => x.status && x.status !== "silver").map((x) => x.file);
      setFileId(rep.load_id); setPick({});
      setMsg(["ok", all ? `Columns of ${rep.file} confirmed.` : (n ? `Saved ${n} column choice(s) for ${rep.file}.` : `${rep.file} was rebuilt.`) + (bad.length ? ` Key columns are still missing in: ${bad.join(", ")}.` : "")]);
      await load(); refresh();
    } catch (e) { setMsg(["err", e.message]); }
    setBusy(false); setJob(null);
  };
  const mapped = rep.headers.filter((h) => IN_USE.includes(h.method) && h.standard).length;
  return (
    <>
      <Header eyebrow="Step 3" title="Column mapping" step="mapping" go={go}>
        <Btn disabled={busy} onClick={() => save(false)}>{busy ? `Working… ${job?.percent ?? 0}%` : changes.length ? `Save ${changes.length} and rebuild ${month(rep)}` : `Rebuild ${month(rep)}`}</Btn>
      </Header>
      <Card>
        <div className="between">
          <label className="field grow">Report
            <select value={slug} onChange={(e) => { setSlug(e.target.value); setMsg(["", ""]); }}>
              {reports.map((r) => <option key={r.report} value={r.report}>{r.name} ({r.files.filter((f) => f.checked_at).length} of {r.files.length} file{r.files.length > 1 ? "s" : ""} confirmed{r.needs_mapping ? " · key columns missing" : ""})</option>)}
            </select>
          </label>
        </div>
        <div className="chips" role="group" aria-label="File to map">
          {rep.files.map((f) => <button key={f.load_id} className={"chip" + (f.load_id === rep.load_id ? " on" : "")} aria-pressed={f.load_id === rep.load_id} disabled={busy} title={f.file} onClick={() => { setFileId(f.load_id); setMsg(["", ""]); }}>{month(f)} · {f.checked_at ? "confirmed" : "to confirm"}</button>)}
        </div>
        <div className="between">
          <div className="grow left"><b>{rep.checked_at ? `You confirmed the columns of ${rep.file} on ${ist(rep.checked_at)}.` : `The columns of ${rep.file} are not confirmed yet.`}</b>
            {rep.previous && <p className="muted small" style={{ margin: "4px 0 0" }}>{!rep.previous.new.length && !rep.previous.gone.length ? `It has the same ${rep.headers.length} headings as ${rep.previous.file} (as on ${dmy(rep.previous.tape)}), so the same columns are filled in below for you to confirm.`
              : `Compared with ${rep.previous.file} (as on ${dmy(rep.previous.tape)}): ${[rep.previous.new.length && `new headings: ${rep.previous.new.join(", ")}`, rep.previous.gone.length && `headings not in this file: ${rep.previous.gone.join(", ")}`].filter(Boolean).join("; ")}. The other headings are filled in as in your other files, for you to confirm.`}</p>}
            {!rep.checked_at && open.length > 0 && <p className="muted small" style={{ margin: "4px 0 0" }}>First choose a column for, or ignore: {open.map((h) => h.header).join(", ")}.</p>}</div>
          {!rep.checked_at && <Btn disabled={busy || open.length > 0} onClick={() => save(true)}>Confirm the columns of this file</Btn>}
        </div>
        <p className="muted">Check the examples of this file below. Choose the standard column for each client header, or ignore it. Your choices are saved for this file. Files of this report that you have not confirmed yet start from them too; files already confirmed do not change. Key columns: {rep.key_columns.join(", ")}.</p>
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
      {rep.rebuild && !busy && <Msg tone="info">The columns of this file have changed since it was last built. Check the list below, then press the rebuild button at the top. The file does not need to be loaded again.</Msg>}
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
          {waiting.length > 0 && <Btn kind="ghost" onClick={() => setPick({ ...pick, ...Object.fromEntries(waiting.map((h) => [h.header, current(h)])) })}>Confirm all {waiting.length} filled in</Btn>}
          <label className="check small"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} />Show only what I have not confirmed</label>
        </div>
        <p className="muted small">Check each column against its examples (the first rows of the file). Press Confirm if it is right, or choose another column, then save. Tests already use the matched columns; confirming records that you checked them.</p>
        {shown.length === 0 && only && <p className="muted">You have confirmed every header. Untick the box to see them.</p>}
        <div className="stack">
          {shown.map((h) => {
            const [tone, note] = NOTE[h.method] || ["gray", h.method];
            // A suggestion for a column that another heading already fills: nothing is preset.
            const by = h.method === "fuzzy" && rep.headers.find((x) => IN_USE.includes(x.method) && x.standard === h.standard);
            const val = pick[h.header] ?? (by ? "" : current(h));
            const ticked = toConfirm(h) && pick[h.header] === current(h);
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
                {toConfirm(h) && <Btn kind="ghost" onClick={() => toggle(h)}>{ticked ? "Undo" : "Confirm"}</Btn>}
              </div>
            );
          })}
        </div>
        {rep.not_in_file.length > 0 && <details><summary className="muted">Standard columns of {rep.name} not in this file ({rep.not_in_file.length})</summary><p className="small">{rep.not_in_file.join(", ")}</p></details>}
      </Card>
      {overview?.steps.readiness && <div><Btn kind="ghost" onClick={() => go("readiness")}>Next: Data readiness</Btn></div>}
    </>
  );
}
