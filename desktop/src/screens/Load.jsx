import React, { useEffect, useState } from "react";
import { Header, Card, Btn, Field, Badge, Msg, NeedEngagement, plural } from "../ui.jsx";
import { api, bytes, count, dmy, monthName as month } from "../api.js";

const MAX_IN_WINDOW = 200 * 1024 * 1024; // larger files are read by the engine, from disk
const OK = /\.(csv|txt|tsv|xlsx|xlsm)$/i;
const KEY_NOTE = {
  none: ["orange", "No PII key entered: files still load, with customer and employee names left blank. Enter the key to fill them."],
  new: ["violet", "This engagement has no key yet. The key is remembered (as a check value, never the key) at the first load."],
  match: ["lime", "Key matches this engagement."],
  mismatch: ["orange", "This is not the key this engagement was loaded with."],
};

// The last day of a month given as yyyy-mm, as yyyy-mm-dd.
const monthEnd = (m) => m && `${m}-${new Date(+m.slice(0, 4), +m.slice(5), 0).getDate()}`;

function Outcomes({ outs }) {
  if (!outs.length) return null;
  const ok = outs.filter((o) => o.ok);
  return (
    <Card>
      <h2>{ok.length} of {plural(outs.length, "file")} loaded</h2>
      <div className="stack">
        {outs.map((o, i) => (
          <div className="row" key={i}>
            <span className="grow left"><b>{o.file}</b><br />
              {o.ok ? <span className="muted">{o.report} · as on {o.tape} · {count(o.rows)} rows · {count(o.rejected)} rejected{(o.months || []).length > 1 ? " · " + o.months.map(([m, n]) => `${month(m)}: ${count(n)} rows`).join(", ") : ""}{o.warnings.length ? " · " + o.warnings.join("; ") : ""}</span>
                : <span className="err">{o.error}{o.candidates.length ? ` Best matches: ${o.candidates.join(", ")}. Pick the report and load it again.` : ""}</span>}
            </span>
            <Badge tone={!o.ok ? "orange" : o.status === "silver" ? "lime" : "violet"}>{!o.ok ? "Failed" : o.status === "silver" ? "Loaded" : "Needs mapping"}</Badge>
          </div>
        ))}
      </div>
      {ok.some((o) => o.status === "needs_mapping") && <p className="err">Some files need their key columns mapped: open Column mapping.</p>}
    </Card>
  );
}

const took = (s) => (s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`);

function Task({ job }) {
  const waiting = job.state === "queued";
  const pct = job.percent ?? 0;
  const name = waiting ? job.files.join(", ") : job.current || job.files[0];
  return (
    <div className="stack">
      <div className="between"><b>{waiting ? "Waiting" : "Loading"} {name}{!waiting && job.total > 1 ? ` (file ${Math.min(job.done + 1, job.total)} of ${job.total})` : ""}</b><b>{waiting ? "In queue" : `${pct}%`}</b></div>
      {!waiting && <div className="bar run" role="progressbar" aria-label={"Loading " + name} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}><div style={{ width: pct + "%" }} /></div>}
      {!waiting && <div className="between small muted"><span>{job.stage || "Preparing"}</span><span>{took(job.seconds || 0)} so far</span></div>}
    </div>
  );
}

export default function Load({ go, engagement, overview, refresh, piiKey, changeKey, state }) {
  const [files, setFiles] = useState([]);
  const [lastDir, setLastDir] = useState("");
  const fileInput = React.useRef(null);
  const [tab, setTab] = useState("upload");
  const [folder, setFolder] = useState("");
  const [found, setFound] = useState([]);
  const [picked, setPicked] = useState([]);
  const [several, setSeveral] = useState(false); // one month in the file, or several
  const [tape, setTape] = useState("");
  const [first, setFirst] = useState(""); // first and last month (yyyy-mm) of a file of several
  const [last, setLast] = useState("");
  const [report, setReport] = useState("");
  const [sheet, setSheet] = useState("");
  const [hdr, setHdr] = useState("");
  const [force, setForce] = useState(false);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState("");
  const [tasks, setTasks] = useState([]); // loads since the app started: waiting, running, finished
  const [sent, setSent] = useState(0); // bumped when a load is handed over, to look at once
  const [err, setErr] = useState("");
  const [outs, setOuts] = useState([]);
  const [loads, setLoads] = useState(null);
  const [disk, setDisk] = useState(null); // the files kept, and the space replaced ones take
  const [asked, setAsked] = useState(false);
  const [dirState, setDirState] = useState(""); // "", "looking", "missing", "empty", "ok"
  const [sub, setSub] = useState(true);
  const [preview, setPreview] = useState({}); // file -> {report, method, score, candidates}
  const [chosen, setChosen] = useState({}); // file -> report slug the auditor confirmed
  const [confirmed, setConfirmed] = useState(false);

  useEffect(() => { if (engagement) { api.loads(engagement).then(setLoads).catch(() => setLoads([])); api.files(engagement).then(setDisk).catch(() => setDisk(null)); } }, [engagement, overview]);
  useEffect(() => {
    if (!folder.trim()) { setFound([]); setDirState(""); return; }
    setDirState("looking");
    const t = setTimeout(() => api.folder(folder.trim().replace(/^"|"$/g, ""), sub)
      .then((r) => {
        const pv = Object.fromEntries((r.preview || []).map((x) => [x.file, x]));
        setFound(r.files); setPreview(pv); setConfirmed(false);
        setChosen(Object.fromEntries(r.files.map((f) => [f, pv[f]?.report || ""])));
        // Files the app recognises are ticked; the rest wait for the auditor to name them.
        setPicked(r.files.filter((f) => pv[f]?.report));
        setDirState(r.exists === false ? "missing" : r.files.length ? "ok" : "empty");
      })
      .catch(() => { setFound([]); setDirState("missing"); }), 300);
    return () => clearTimeout(t);
  }, [folder, sub]);
  if (!engagement) return <><Header eyebrow="Step 2" title="Load data" /><NeedEngagement go={go} /></>;

  // Copy the FileList now: the input is cleared right after, which empties a live FileList.
  // The window would have to read these itself, which freezes it on very large files.
  const add = (list) => {
    const picked = Array.from(list);
    const big = picked.filter((f) => f.size > MAX_IN_WINDOW);
    setErr(big.length ? `${big.map((f) => f.name).join(", ")}: too large to drop here. Click the box and choose it instead, or use "Files in a folder on this computer".` : "");
    setFiles((f) => [...f, ...picked.filter((x) => x.size <= MAX_IN_WINDOW)]);
  };
  const good = files.filter((f) => OK.test(f.name));
  const asOn = several ? monthEnd(last) : tape;
  const opts = { tape: asOn, from_month: several ? first && first + "-01" : tape, report, sheet, header_row: hdr, force: force ? "1" : "" };
  const ks = overview?.key_status || "none";
  const ready = () => {
    if (several && (!first || !last)) { setErr("Enter the first and the last month in the file."); return false; }
    if (several && first >= last) { setErr("The last month must be after the first month. For one month, choose \"One month in the file\"."); return false; }
    if (!asOn) { setErr("Enter the as-on date of these files (the month end)."); return false; }
    if (asOn.slice(0, 7) > new Date().toLocaleDateString("en-CA").slice(0, 7)) { setErr(`${dmy(asOn)} is in the future. Check the year, and enter the month the file is for.`); return false; }
    if (ks === "mismatch") { setErr("The PII key does not match this engagement. Check the key."); return false; }
    setErr(""); return true;
  };
  // Files chosen with the PC's own picker carry a path: the engine reads them from disk
  // (any size). Dropped files are sent by the window, which cannot read very large files.
  const browse = async (ev) => {
    ev.preventDefault();
    if (busy) return;
    setErr(""); setBusy("Choose the files in the window that opened");
    try {
      const r = await api.pickFiles(lastDir);
      if (r.files?.length) { setFiles((f) => [...f, ...r.files]); setLastDir(r.files[0].path.replace(/[\\/][^\\/]*$/, "")); }
    } catch (e) { if (e.status === 501) fileInput.current?.click(); else setErr(e.message); }
    finally { setBusy(""); }
  };
  // The engine loads in the background; this screen only follows it, so leaving the screen
  // (or closing the window) changes nothing and coming back shows where it has got to.
  const ended = React.useRef(null);
  useEffect(() => {
    if (!engagement) return undefined;
    let gone = false, timer;
    const look = async () => {
      let wait = 4000;
      try {
        const t = await api.loadTasks(engagement);
        if (gone) return;
        setTasks(t);
        const n = t.filter((x) => x.state === "done" || x.state === "failed").length;
        if (ended.current !== null && n > ended.current) refresh();
        ended.current = n;
        if (n < t.length) wait = 700;
      } catch { /* the next look tries again */ }
      if (!gone) timer = setTimeout(look, wait);
    };
    look();
    return () => { gone = true; clearTimeout(timer); };
  }, [engagement, sent]);
  const loadUploads = async () => {
    if (!ready()) return;
    setOuts([]);
    const res = [];
    const onDisk = good.filter((f) => f.path);
    if (onDisk.length) {
      setBusy("Handing over the files");
      try { await api.loadPaths(engagement, { paths: onDisk.map((f) => f.path), ...opts }); }
      catch (e) { res.push({ file: onDisk.map((f) => f.name).join(", "), ok: false, error: e.message, candidates: [], warnings: [] }); }
    }
    const dropped = good.filter((x) => !x.path);
    for (const [i, f] of dropped.entries()) {
      setBusy(`Sending ${f.name} (${i + 1} of ${dropped.length})`);
      try { await api.upload(engagement, f, opts); } catch (e) {
        const unread = /could not be read|NotReadable/i.test(e.message);
        res.push({ file: f.name, ok: false, error: unread ? "The app window could not read this file (very large, or not fully on this computer, e.g. an online-only OneDrive file). Click the box to choose it with Browse instead, which lets the engine read it from disk." : e.message, candidates: [], warnings: [] });
      }
    }
    setBusy(""); setOuts(res); setFiles([]); setSent((n) => n + 1);
  };
  const loadFolder = async () => {
    if (!ready()) return;
    if (!confirmed) { setErr("Confirm the report of each file first (tick \"I have checked the report of each selected file\")."); return; }
    setBusy("Handing over the files"); setOuts([]);
    const reports = Object.fromEntries(picked.map((f) => [f, chosen[f] || ""]));
    try { await api.loadFolder(engagement, { folder: folder.trim().replace(/^"|"$/g, ""), files: picked, recursive: sub, reports, ...opts }); setPicked([]); setConfirmed(false); } catch (e) { setErr(e.message); }
    setBusy(""); setSent((n) => n + 1);
  };
  const [tone, note] = KEY_NOTE[ks];
  const sameDate = (disk?.files || []).filter((f) => f.as_on === asOn);
  const free = async () => {
    setAsked(false); setErr("");
    try { setDisk(await api.freeSpace(engagement)); } catch (e) { setErr(e.message); }
  };
  const active = tasks.filter((t) => t.state === "queued" || t.state === "running");
  const finished = tasks.filter((t) => t.state === "done" || t.state === "failed").reverse().flatMap((t) => t.result
    || [{ file: t.files.join(", "), ok: false, error: t.error, candidates: [], warnings: [] }]);
  return (
    <>
      <Header eyebrow="Step 2" title="Load data" step="load" go={go} sub="Load the client's reports: choose files, or pick a folder and confirm which report each file is." />
      <Card>
        <h2>Two files your team prepares</h2>
        <p className="muted small" style={{ margin: 0 }}>Reports 1 to 11 come from the client. Two more are yours, loaded here the same way, each as its own file:</p>
        <ul className="small muted" style={{ margin: "4px 0 0", paddingLeft: 18, lineHeight: 1.7 }}>
          <li><b>CT, Bank control totals:</b> for each report and month, the record count and main amount that the team takes itself from the Bank's / BFIL's system (not from the client's extracts). Test DCI-01 and the workbook's Control totals sheet agree every report to it. Without it those columns stay blank.</li>
          <li><b>GL, Fee ledger and invoices:</b> the BC fee booked by month and fee code (F1 to F9), from the general ledger. The fee recompute is compared with it.</li>
        </ul>
        <p className="muted small" style={{ margin: "4px 0 0" }}>The columns of both are in Upload_formats_CT_and_GL.xlsx (also in the user guide).</p>
      </Card>
      <div className="split">
        <Card className="grow1">
          <h2>PII key</h2>
          <Field id="key" label="PII key for this engagement">
            <input id="key" type="password" autoComplete="off" value={piiKey} onChange={(e) => changeKey(e.target.value)} placeholder="Kept only while the app is open" />
          </Field>
          <Badge tone={tone}>{ks === "match" ? "Key matches" : ks === "mismatch" ? "Wrong key" : ks === "new" ? "New key" : "No key"}</Badge>
          <p className="muted small">{note} Use the same key for every load of this engagement.</p>
        </Card>
        <Card className="grow2">
          <div className="chips" role="tablist">
            <button role="tab" aria-selected={tab === "upload"} className={"chip" + (tab === "upload" ? " dark" : "")} onClick={() => setTab("upload")}>Choose files</button>
            <button role="tab" aria-selected={tab === "folder"} className={"chip" + (tab === "folder" ? " dark" : "")} onClick={() => setTab("folder")}>Files in a folder on this computer</button>
          </div>
          {tab === "upload" ? (
            <>
              <label className={"drop" + (over ? " over" : "")} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
                onDrop={(e) => { e.preventDefault(); setOver(false); add(e.dataTransfer.files); }} onClick={browse}>
                <input ref={fileInput} type="file" multiple hidden accept=".csv,.txt,.tsv,.xlsx,.xlsm" onClick={(e) => e.stopPropagation()} onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
                <b>Click to choose files (any size), or drop them here (up to 200 MB)</b><span className="muted">CSV, TXT, TSV or XLSX. Save .xls as .xlsx first.</span>
              </label>
              <div className="stack">
                {files.map((f, i) => (
                  <div className="row" key={i}>
                    <span className="grow left">{f.name} <span className="muted small">{(f.size / 1024).toLocaleString("en-IN", { maximumFractionDigits: 0 })} KB</span></span>
                    <Badge tone={OK.test(f.name) ? "lime" : "orange"}>{OK.test(f.name) ? "Supported" : "Unsupported"}</Badge>
                    <button className="chip" aria-label={"Remove " + f.name} onClick={() => setFiles(files.filter((_, j) => j !== i))}>Remove</button>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <>
              <Field id="dir" label="Folder">
                <div className="inline">
                  <input id="dir" className="grow1" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="Choose a folder, or paste its path" />
                  <Btn kind="ghost" onClick={async () => { try { const r = await api.pickFolder(folder); if (r.path) setFolder(r.path); } catch (e) { setErr(e.message); } }}>Browse…</Btn>
                </div>
              </Field>
              <label className="check"><input type="checkbox" checked={sub} onChange={(e) => setSub(e.target.checked)} />Include files in subfolders</label>
              {dirState === "looking" && <p className="muted">Looking in that folder…</p>}
              {dirState === "missing" && <p className="err">That folder does not exist on this computer. Check the path (you can paste it from File Explorer's address bar).</p>}
              {dirState === "empty" && <p className="muted">{sub ? "No CSV, TXT, TSV or XLSX files in that folder or its subfolders." : "No CSV, TXT, TSV or XLSX files directly in that folder. Tick \"Include files in subfolders\" to search inside them."}</p>}
              {dirState === "ok" && <div className="between small"><span className="muted">{plural(picked.length, "file")} of {found.length} selected</span>
                <button className="chip" onClick={() => setPicked(picked.length === found.length ? [] : found)}>{picked.length === found.length ? "Select none" : "Select all"}</button></div>}
              {found.length > 0 && (
                <div className="table-wrap scroll">
                  <table>
                    <thead><tr><th style={{ width: 36 }}></th><th>File</th><th>Report (detected from its columns; change if wrong)</th><th className="r">Match</th></tr></thead>
                    <tbody>{found.map((f) => {
                      const pv = preview[f] || {};
                      return (
                        <tr key={f}>
                          <td><input type="checkbox" aria-label={"Load " + f} checked={picked.includes(f)} onChange={(e) => { setConfirmed(false); setPicked(e.target.checked ? [...picked, f] : picked.filter((x) => x !== f)); }} /></td>
                          <td>{f}{pv.error && <div className="err small">{pv.error}</div>}</td>
                          <td>
                            <select aria-label={"Report for " + f} value={chosen[f] || ""} onChange={(e) => { setConfirmed(false); setChosen({ ...chosen, [f]: e.target.value }); if (e.target.value && !picked.includes(f)) setPicked([...picked, f]); }}>
                              <option value="">Not recognised: pick the report</option>
                              {(state?.reports || []).map((r) => <option key={r.slug} value={r.slug}>{r.name}</option>)}
                            </select>
                          </td>
                          <td className="r"><Badge tone={pv.method === "none" || !pv.report ? "orange" : pv.score >= 0.5 || pv.method === "filename" ? "lime" : "violet"}>{pv.method === "filename" ? "File name" : pv.report ? `${Math.round((pv.score || 0) * 100)}% of columns` : "No match"}</Badge></td>
                        </tr>
                      );
                    })}</tbody>
                  </table>
                </div>
              )}
              {found.length > 0 && <label className="check"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />I have checked the report of each selected file{picked.some((f) => !chosen[f]) ? ` (${picked.filter((f) => !chosen[f]).length} still to name: they will be detected on load)` : ""}</label>}
            </>
          )}
          <div className="chips" role="radiogroup" aria-label="Months in the file">
            <button role="radio" aria-checked={!several} className={"chip" + (several ? "" : " dark")} onClick={() => setSeveral(false)}>One month in the file</button>
            <button role="radio" aria-checked={several} className={"chip" + (several ? " dark" : "")} onClick={() => setSeveral(true)}>Several months in the file</button>
          </div>
          {several && <p className="muted small" style={{ margin: 0 }}>Enter the first and last month. Each row is used in the month of its own date (the disbursement date in the Disbursement register, the month column in the Portfolio file), and after the load you see the months found with their rows.</p>}
          <div className="grid4">
            {several ? <>
              <Field id="m1" label="First month in the file"><input id="m1" type="month" value={first} onChange={(e) => setFirst(e.target.value)} /></Field>
              <Field id="m2" label="Last month in the file"><input id="m2" type="month" value={last} onChange={(e) => setLast(e.target.value)} /></Field>
            </> : <Field id="asof" label="As-on date (month end)"><input id="asof" type="date" value={tape} onChange={(e) => setTape(e.target.value)} /></Field>}
            <Field id="rep" label="Report">
              <select id="rep" value={report} onChange={(e) => setReport(e.target.value)}>
                <option value="">Detect automatically</option>
                {(state?.reports || []).map((r) => <option key={r.slug} value={r.slug}>{r.name}</option>)}
              </select>
            </Field>
            <Field id="sh" label="Sheet (Excel, optional)"><input id="sh" value={sheet} onChange={(e) => setSheet(e.target.value)} /></Field>
            <Field id="hr" label="Header row (optional)"><input id="hr" type="number" min="1" value={hdr} onChange={(e) => setHdr(e.target.value)} /></Field>
          </div>
          <label className="check"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />Reload even if this exact file was loaded before</label>
          {sameDate.length > 0 && <Msg tone="info">Already loaded as on {dmy(asOn)}: {sameDate.map((f) => `${f.name} (${f.file})`).join(", ")}. A different file for the same report and date replaces it. Files of another month need their own month end here, and are kept beside it.</Msg>}
          <Msg tone="err">{err}</Msg>
          {tab === "upload"
            ? <Btn disabled={!good.length || !!busy} onClick={loadUploads}>{busy || `Load ${good.length || ""} file${good.length === 1 ? "" : "s"}`}</Btn>
            : <Btn disabled={!picked.length || !!busy} onClick={loadFolder}>{busy || `Load ${picked.length} selected file${picked.length === 1 ? "" : "s"}`}</Btn>}
          {!busy && !(tab === "upload" ? good : picked).length && <p className="muted small" style={{ margin: 0 }}>{tab === "upload" ? "Choose a file in the box above first. The list is emptied after each load, so to load a file again, choose it again." : "Choose the folder and tick at least one file first."}</p>}
          <p className="muted small">A file of one month takes its month end as the as-on date. A file with more than one month (a quarter, the year) goes under "Several months in the file". The report, header row and column names are detected for you.</p>
        </Card>
      </div>
      {active.length > 0 && (
        <Card>
          <h2>Loading now</h2>
          {active.map((t) => <Task key={t.id} job={t} />)}
          <p className="muted small" style={{ margin: 0 }}>You can add more files: they load one after another. Loading goes on if you open another screen, minimise or close this window. Keep the PC on, and leave the small black engine window open.</p>
        </Card>
      )}
      <Outcomes outs={[...outs, ...finished]} />
      <Card>
        <h2>Loaded so far</h2>
        {loads === null ? <p className="muted">Loading…</p> : loads.length === 0 ? <p className="muted">Nothing loaded yet.</p> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Report</th><th>Months</th><th>File</th><th>Status</th><th className="r">Rows</th><th className="r">Rejected</th><th className="r">Duplicate keys</th><th>Missing required</th></tr></thead>
            <tbody>{loads.map((r) => (
              <tr key={r.load_id}><td>{r.report}</td><td>{(r.months || []).length > 1 ? r.months.map(month).join(", ") : month((r.months || [])[0] || r.tape)}</td><td>{r.file}</td><td><Badge tone={r.status === "silver" ? "lime" : "violet"}>{r.status === "silver" ? "Loaded" : "Needs mapping"}</Badge></td>
                <td className="r">{count(r.rows)}</td><td className="r">{count(r.rejected)}</td><td className="r">{count(r.duplicate_keys)}</td><td>{r.missing_required.join(", ")}</td></tr>
            ))}</tbody>
          </table></div>
        )}
        {disk?.unused > 0 && active.length === 0 && (
          <div className="stack">
            <div className="between">
              <span className="small">Files that nothing uses any more take <b>{bytes(disk.unused)}</b>{disk.replaced.length > 0 ? `: ${disk.replaced.map((r) => `${r.file} (${r.report}, as on ${dmy(r.as_on)}), since replaced`).join("; ")}` : " (left by loads that did not finish)"}.</span>
              {!asked && <Btn kind="ghost" onClick={() => setAsked(true)}>Free up {bytes(disk.unused)}</Btn>}
            </div>
            {asked && <div className="between"><Msg tone="info">This deletes the app's copies of those files for good. The files in use and your own originals are not touched, and the record of each load stays.</Msg><div className="inline"><Btn kind="ghost" onClick={() => setAsked(false)}>Keep them</Btn><Btn onClick={free}>Delete the copies</Btn></div></div>}
          </div>
        )}
      </Card>
    </>
  );
}
