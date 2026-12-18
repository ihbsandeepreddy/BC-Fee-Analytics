import React, { useEffect, useMemo, useState } from "react";
import { Header, Card, Btn, Badge, Field, Msg, NeedEngagement } from "../ui.jsx";
import { api, count } from "../api.js";

const clone = (o) => JSON.parse(JSON.stringify(o));
const isStructured = (p) => p.default !== null && typeof p.default === "object";
const show = (v) => (v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v));

function parse(p, text) {
  const t = text.trim();
  if (t === "") return null;
  if (isStructured(p) || t.startsWith("[") || t.startsWith("{")) {
    try { return JSON.parse(t); } catch { return t; }
  }
  const num = Number(t.replace(/,/g, ""));
  return Number.isFinite(num) ? num : t;
}

export default function Settings({ go, engagement, refresh }) {
  const [data, setData] = useState(null);
  const [s, setS] = useState(null);
  const [hol, setHol] = useState("");
  const [text, setText] = useState({}); // parameter name -> typed text
  const [q, setQ] = useState("");
  const [only, setOnly] = useState(false);
  const [msg, setMsg] = useState(["", ""]);
  const [busy, setBusy] = useState(false);
  const [cfg, setCfg] = useState(null); // config export result or a file chosen to import
  const load = () => api.settings(engagement).then((d) => {
    setData(d); setS(clone(d.settings)); setHol((d.settings.holidays || []).join("\n"));
    setText(Object.fromEntries(d.parameters.map((p) => [p.key, show(p.value)])));
  }).catch((e) => setMsg(["err", e.message]));
  useEffect(() => { if (engagement) load(); }, [engagement]);
  const groups = useMemo(() => {
    if (!data) return [];
    const t = q.toLowerCase();
    return data.sections.map((sec) => ({
      ...sec,
      params: data.parameters.filter((p) => p.section === sec.id
        && (!only || (text[p.key] ?? "") !== "")
        && (!t || p.label.toLowerCase().includes(t) || p.name.includes(t) || p.ref.toLowerCase().includes(t) || p.title.toLowerCase().includes(t))),
    })).filter((g) => g.params.length);
  }, [data, q, only, text]);
  if (!engagement) return <><Header eyebrow="Step 6" title="Analytics settings" /><NeedEngagement go={go} /></>;
  if (!data || !s) return <><Header eyebrow="Step 6" title="Analytics settings" />{msg[1] ? <Msg tone="err">{msg[1]}</Msg> : <div className="skeleton" style={{ height: 300 }} />}</>;

  const set = (path, v) => setS((old) => { const o = clone(old); let cur = o; path.slice(0, -1).forEach((k) => (cur = cur[k])); cur[path[path.length - 1]] = v; return o; });
  const changed = Object.values(text).filter((v) => v !== "").length;
  const save = async () => {
    setBusy(true); setMsg(["", ""]);
    const params = {};
    data.parameters.forEach((p) => { const v = parse(p, text[p.key] ?? ""); if (v !== null) params[p.key] = v; });
    try {
      const holidays = hol.split(/[\s,]+/).filter(Boolean);
      const d = await api.saveSettings(engagement, { ...s, holidays, params });
      setData(d); setS(clone(d.settings)); setHol((d.settings.holidays || []).join("\n"));
      setMsg(["ok", `Saved. ${Object.keys(params).length} test parameter${Object.keys(params).length === 1 ? "" : "s"} differ from the defaults. The next run uses these values.`]);
      refresh();
    } catch (e) { setMsg(["err", e.message]); }
    setBusy(false);
  };
  const reset = () => { setText(Object.fromEntries(data.parameters.map((p) => [p.key, ""]))); setS(clone(data.defaults)); setHol(""); setMsg(["info", "Defaults restored on screen. Save to keep them."]); };
  const exportCfg = async () => {
    setMsg(["", ""]);
    try {
      const d = await api.exportConfig(engagement);
      setCfg({ exported: d });
      setMsg(["ok", `Configuration saved as ${d.file}. It holds these settings and the confirmed column mappings, never client data.`]);
    } catch (e) { setMsg(["err", e.message]); }
  };
  const pickCfg = async (file) => {
    if (!file) return;
    try {
      const doc = JSON.parse(await file.text());
      if (doc.format !== "bcfee-config") throw new Error("not a BC Fee Analytics configuration file");
      setCfg({ pending: doc, name: file.name, settings: true, mappings: true, review_dates: false });
    } catch (e) { setMsg(["err", `${file.name}: ${e.message.replace(/^JSON.parse: /, "")}`]); }
  };
  const importCfg = async () => {
    setBusy(true); setMsg(["", ""]);
    try {
      const d = await api.importConfig(engagement, cfg.pending, { settings: cfg.settings, mappings: cfg.mappings, review_dates: cfg.review_dates });
      setData(d); setS(clone(d.settings));
      setText(Object.fromEntries(d.parameters.map((p) => [p.key, show(p.value)])));
      const bits = [];
      if (d.settings) bits.push("settings applied");
      if (d.reports.length) bits.push(`mappings added for ${d.reports.join(", ")}`);
      if (d.rebuilt.length) bits.push(`loaded data rebuilt for ${d.rebuilt.join(", ")}`);
      if (d.skipped.length) bits.push(`skipped: ${d.skipped.join("; ")}`);
      setMsg(["ok", `Imported ${cfg.name}: ${bits.join("; ") || "nothing new to apply"}.`]);
      setCfg(null); refresh();
    } catch (e) { setMsg(["err", e.message]); }
    setBusy(false);
  };
  return (
    <>
      <Header eyebrow="Step 6" title="Analytics settings" step="settings" go={go}>
        <Btn kind="ghost" onClick={reset}>Restore defaults</Btn>
        <Btn disabled={busy} onClick={save}>{busy ? "Saving…" : "Save settings"}</Btn>
        <Btn kind="lime" onClick={async () => { await save(); go("run"); }}>Save and run tests</Btn>
      </Header>
      <Msg tone={msg[0]}>{msg[1]}</Msg>
      <Card>
        <div className="between">
          <div>
            <h2>Configuration file</h2>
            <p className="sub" style={{ marginTop: 4 }}>Carry these settings and column mappings to the next year or a colleague. The file never contains client data, file names or the PII key.</p>
          </div>
          <div className="inline" style={{ flexShrink: 0 }}>
            <Btn kind="ghost" onClick={exportCfg}>Export configuration</Btn>
            <label className="btn ghost" style={{ cursor: "pointer" }}>Import configuration<input type="file" accept=".json,application/json" hidden onChange={(e) => { pickCfg(e.target.files[0]); e.target.value = ""; }} /></label>
          </div>
        </div>
        {cfg?.exported && (
          <div className="inline" style={{ marginTop: 10 }}>
            <Badge>{cfg.exported.file}</Badge>
            <Btn kind="ghost" onClick={() => api.openExport(engagement, cfg.exported.path, true)}>Show in folder</Btn>
          </div>
        )}
        {cfg?.pending && (
          <div className="stack" style={{ marginTop: 12 }}>
            <p className="small" style={{ margin: 0 }}><b>{cfg.name}</b>, exported from “{cfg.pending.exported_from}” on {String(cfg.pending.exported_at).slice(0, 10)}: {Object.keys(cfg.pending.settings?.params || {}).length} changed parameters, mappings for {Object.keys(cfg.pending.mappings || {}).length} report(s).</p>
            <label className="switch"><input type="checkbox" checked={cfg.settings} onChange={(e) => setCfg({ ...cfg, settings: e.target.checked })} />Analytics settings (threshold, financial year, holidays, test parameters, team)</label>
            <label className="switch"><input type="checkbox" checked={cfg.review_dates} disabled={!cfg.settings} onChange={(e) => setCfg({ ...cfg, review_dates: e.target.checked })} />Also take its review period (off keeps this engagement's dates)</label>
            <label className="switch"><input type="checkbox" checked={cfg.mappings} onChange={(e) => setCfg({ ...cfg, mappings: e.target.checked })} />Column mappings (reports already loaded are rebuilt with them)</label>
            <div className="inline"><Btn disabled={busy || (!cfg.settings && !cfg.mappings)} onClick={importCfg}>{busy ? "Importing…" : "Import into this engagement"}</Btn><Btn kind="ghost" onClick={() => setCfg(null)}>Cancel</Btn></div>
          </div>
        )}
      </Card>
      <div className="grid2">
        <Card>
          <h2>Engagement</h2>
          <p className="sub">The yellow cells at the top of the Basic Analytics and Fraud Risk Analytics sheets. The threshold, financial year and holidays go into every test's SQL.</p>
          <div className="grid4">
            <Field id="cl" label="Client"><input id="cl" value={s.client || ""} onChange={(e) => set(["client"], e.target.value)} /></Field>
            <Field id="pl" label="Period (label)"><input id="pl" value={s.period || ""} onChange={(e) => set(["period"], e.target.value)} /></Field>
            <Field id="fs" label="Financial year start"><input id="fs" type="date" value={s.fy_start || ""} onChange={(e) => set(["fy_start"], e.target.value)} /></Field>
            <Field id="fe" label="Financial year end"><input id="fe" type="date" value={s.fy_end || ""} onChange={(e) => set(["fy_end"], e.target.value)} /></Field>
            <Field id="th" label="Threshold (₹)"><input id="th" type="number" min="0" step="1000" value={s.threshold ?? ""} onChange={(e) => set(["threshold"], e.target.value)} /></Field>
          </div>
          <p className="muted small" style={{ margin: 0 }}>Propose 50% of performance materiality as the threshold; the partner approves it before any comparison. Differences above it are exceptions.</p>
        </Card>
        <Card>
          <h2>Review period</h2>
          <p className="sub">The months the run covers. Leave blank for the financial year above.</p>
          <div className="grid4">
            <Field id="ps" label="Period start"><input id="ps" type="date" value={s.review.period_start || ""} onChange={(e) => set(["review", "period_start"], e.target.value || null)} /></Field>
            <Field id="pe" label="Period end"><input id="pe" type="date" value={s.review.period_end || ""} onChange={(e) => set(["review", "period_end"], e.target.value || null)} /></Field>
          </div>
          <p className="muted small" style={{ margin: 0 }}>{(data.months || []).length ? `Portfolio months loaded: ${data.months[0]} to ${data.months[data.months.length - 1]} (${data.months.length})` : "No portfolio file loaded yet."}</p>
        </Card>
      </div>

      <div className="grid2">
        <Card>
          <h2>Bank holidays</h2>
          <p className="sub">Dates the branches were shut (Sundays always count). Transactions on these days are odd days for DTL-02. One date a line, YYYY-MM-DD.</p>
          <textarea aria-label="Bank holidays" rows={6} value={hol} onChange={(e) => setHol(e.target.value)} placeholder={"2026-08-15\n2026-10-02"} style={{ width: "100%", fontFamily: "ui-monospace,Consolas,monospace" }} />
          <p className="muted small" style={{ margin: 0 }}>{hol.split(/[\s,]+/).filter(Boolean).length} holidays entered.</p>
        </Card>
        <Card>
          <h2>Engagement team</h2>
          <p className="sub">Shown on the working papers and offered on sign-offs.</p>
          <div className="grid4">
            {[["firm", "Firm"], ["frn", "Firm registration no. (FRN)"], ["partner", "Engagement partner"], ["preparer", "Preparer"], ["reviewer", "Reviewer"]].map(([k, label]) => (
              <Field key={k} id={"tm-" + k} label={label}><input id={"tm-" + k} value={s.team?.[k] || ""} onChange={(e) => set(["team", k], e.target.value)} /></Field>
            ))}
          </div>
        </Card>
      </div>

      <Card>
        <h2>Excel workbook</h2>
        <p className="sub">Every cell except the team's yellow input cells is locked with this password. The high-risk lists pick this many LANs and customers by risk score, at least one from every test with exceptions. Variances above the tolerable deviation are highlighted on the Input reports sheet.</p>
        <div className="grid4">
          <Field id="wb-pw" label="Sheet password"><input id="wb-pw" type="text" autoComplete="off" value={s.workbook?.password ?? ""} onChange={(e) => set(["workbook", "password"], e.target.value)} /></Field>
          <Field id="wb-rs" label="High-risk samples (LANs)"><input id="wb-rs" type="number" min="0" max="5000" value={s.workbook?.risk_samples ?? ""} onChange={(e) => set(["workbook", "risk_samples"], e.target.value)} /></Field>
          <Field id="wb-rc" label="High-risk customers"><input id="wb-rc" type="number" min="0" max="5000" value={s.workbook?.risk_customers ?? ""} onChange={(e) => set(["workbook", "risk_customers"], e.target.value)} /></Field>
          <Field id="wb-td" label="Tolerable deviation (%)"><input id="wb-td" type="number" min="0" step="0.5" value={s.workbook?.tolerable_deviation_pct ?? ""} onChange={(e) => set(["workbook", "tolerable_deviation_pct"], e.target.value)} /></Field>
        </div>
        <p className="muted small" style={{ margin: 0 }}>Leave the password blank to leave the sheets unlocked. Excel's sheet password stops edits; it is not encryption.</p>
      </Card>

      <Card>
        <div className="between">
          <div><h2>Test parameters</h2><p className="sub" style={{ marginTop: 4 }}>{data.parameters.length} values across the Basic Analytics and Fraud Risk Analytics tests: tolerances, windows, minimum counts and ratios. Blank keeps the program's default; a value here applies to that test only.</p></div>
          <Badge tone={changed ? "violet" : "gray"}>{changed} changed</Badge>
        </div>
        <div className="grid4">
          <input type="search" aria-label="Search parameters" placeholder="Search a parameter or a test (e.g. window, CTT-01)" value={q} onChange={(e) => setQ(e.target.value)} />
          <label className="switch"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} />Only changed values</label>
        </div>
        {groups.map((g, gi) => (
          <details key={g.id} open={!!q || only || gi < 2}>
            <summary><b>{g.title}</b> <span className="muted small">· {g.params.length}</span></summary>
            <div className="table-wrap" style={{ marginTop: 8, maxHeight: "none" }}><table>
              <thead><tr><th style={{ width: 110 }}>Test</th><th style={{ width: "26%" }}>Parameter</th><th style={{ width: 80 }}>Unit</th><th style={{ width: 150 }}>Default</th><th>Value for this client</th></tr></thead>
              <tbody>{g.params.map((p) => {
                const v = text[p.key] ?? "";
                return (
                  <tr key={p.key}>
                    <td><span title={p.title} className="badge gray">{p.ref}</span></td>
                    <td><b>{p.label}</b><br /><span className="muted small">{p.title}</span></td>
                    <td className="small">{p.unit_label || "-"}</td>
                    <td className="small mono" style={{ wordBreak: "break-word" }}>{typeof p.default === "number" ? p.default.toLocaleString("en-IN") : show(p.default)}</td>
                    <td>{isStructured(p)
                      ? <textarea rows={2} className={v ? "changed" : ""} aria-label={`${p.ref} ${p.label}`} placeholder={show(p.default)} value={v} onChange={(e) => setText({ ...text, [p.key]: e.target.value })} style={{ width: "100%", fontFamily: "ui-monospace,Consolas,monospace", fontSize: 12 }} />
                      : <input className={v ? "changed" : ""} aria-label={`${p.ref} ${p.label}`} placeholder={show(p.default)} value={v} onChange={(e) => setText({ ...text, [p.key]: e.target.value })} style={{ width: "100%" }} />}</td>
                  </tr>
                );
              })}</tbody>
            </table></div>
          </details>
        ))}
        {groups.length === 0 && <p className="muted">No parameter matches.</p>}
      </Card>
    </>
  );
}
