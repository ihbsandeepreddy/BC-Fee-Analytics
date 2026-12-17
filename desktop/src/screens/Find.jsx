import React, { useEffect, useMemo, useState } from "react";
import { Header, Card, Btn, Badge, Field, Msg, NeedEngagement } from "../ui.jsx";
import { api, count } from "../api.js";

const csvCell = (v) => { const s = v === null || v === undefined ? "" : String(v); return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };

export default function Find({ go, engagement }) {
  const [src, setSrc] = useState(null);
  const [layer, setLayer] = useState("typed");
  const [table, setTable] = useState("*");
  const [column, setColumn] = useState("lan");
  const [op, setOp] = useState("equals");
  const [value, setValue] = useState("");
  const [res, setRes] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => { setSrc(null); if (engagement) api.sources(engagement).then(setSrc).catch((e) => setErr(e.message)); }, [engagement]);
  const tables = useMemo(() => (src?.tables || []).filter((t) => t.layer === layer), [src, layer]);
  const columns = useMemo(() => {
    if (table === "*") {
      const seen = new Map();
      tables.forEach((t) => t.columns.forEach((c) => seen.set(c.name, (seen.get(c.name) || 0) + 1)));
      return [...seen.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([name, n]) => ({ name, n }));
    }
    return (tables.find((t) => t.name === table)?.columns || []).map((c) => ({ name: c.name, type: c.type }));
  }, [tables, table]);
  useEffect(() => { if (columns.length && !columns.some((c) => c.name === column)) setColumn(columns[0].name); }, [columns]);
  if (!engagement) return <><Header eyebrow="Step 5" title="Find records" /><NeedEngagement go={go} /></>;

  const search = async (e) => {
    e?.preventDefault(); setErr(""); setBusy(true);
    try { setRes(await api.find(engagement, { table, column, op, value })); } catch (x) { setErr(x.message); setRes(null); }
    setBusy(false);
  };
  const download = (b) => {
    const text = [b.columns.map(csvCell).join(","), ...b.rows.map((r) => r.map(csvCell).join(","))].join("\r\n");
    const url = URL.createObjectURL(new Blob(["﻿" + text], { type: "text/csv" }));
    Object.assign(document.createElement("a"), { href: url, download: `${b.table}_${column}.csv` }).click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  };
  const reportOf = (name) => src?.tables.find((t) => t.name === name)?.report || name;

  return (
    <>
      <Header eyebrow="Step 5" title="Find records">
        <Btn kind="ghost" onClick={() => go("settings")}>Next: Analytics settings</Btn>
      </Header>
      <Card>
        <p className="sub" style={{ margin: 0 }}>Search any value, such as a LAN or customer ID, across all loaded reports or one. Each match shows its file and row number.</p>
        {!src && !err && <div className="skeleton" style={{ height: 48 }} />}
        {src && (
          <form className="grid4" onSubmit={search}>
            <Field id="ly" label="Data">
              <select id="ly" value={layer} onChange={(e) => { setLayer(e.target.value); setTable(e.target.value === "typed" ? "*" : (src.tables.find((t) => t.layer === e.target.value)?.name || "")); }}>
                <option value="typed">Typed (standard columns)</option>
                <option value="as received">As received (client's columns and text)</option>
              </select>
            </Field>
            <Field id="tb" label="Report">
              <select id="tb" value={table} onChange={(e) => setTable(e.target.value)}>
                {layer === "typed" && <option value="*">All reports</option>}
                {tables.map((t) => <option key={t.name} value={t.name}>{t.report}</option>)}
              </select>
            </Field>
            <Field id="cl" label="Column">
              <select id="cl" value={column} onChange={(e) => setColumn(e.target.value)}>
                {columns.map((c) => <option key={c.name} value={c.name}>{c.name}{c.n ? ` (${c.n} report${c.n === 1 ? "" : "s"})` : c.type ? ` · ${c.type.toLowerCase()}` : ""}</option>)}
              </select>
            </Field>
            <Field id="op" label="Match">
              <select id="op" value={op} onChange={(e) => setOp(e.target.value)}>{src.ops.map((o) => <option key={o}>{o}</option>)}</select>
            </Field>
            <Field id="vl" label="Value"><input id="vl" value={value} disabled={op === "is blank"} onChange={(e) => setValue(e.target.value)} placeholder="e.g. L2000005" autoFocus /></Field>
            <Btn type="submit" disabled={busy || (!value.trim() && op !== "is blank")}>{busy ? "Searching…" : "Find"}</Btn>
          </form>
        )}
        <Msg tone="err">{err}</Msg>
      </Card>
      {res && (
        <Card>
          <div className="between"><h2>{res.total ? `${count(res.total)} matching row${res.total === 1 ? "" : "s"}` : "No match"}</h2>{res.blocks.length > 1 && <span className="muted">in {res.blocks.length} reports</span>}</div>
          {res.total === 0 && <p className="muted">Nothing in the loaded data has {column} {op} “{value}”. Try “contains”, or the data as received.</p>}
          {res.blocks.map((b) => (
            <div key={b.table} className="stack">
              <div className="between">
                <div className="inline"><b>{reportOf(b.table)}</b><Badge tone="violet">{count(b.matches)}</Badge>{b.matches > b.rows.length && <span className="muted small">showing the first {count(b.rows.length)}</span>}</div>
                <button className="chip" onClick={() => download(b)}>Download CSV</button>
              </div>
              <div className="table-wrap"><table>
                <thead><tr>{b.columns.map((c) => <th key={c}>{c === "_source_file" ? "File" : c === "_row_no" ? "Row" : c === "_tape_date" ? "As on" : c}</th>)}</tr></thead>
                <tbody>{b.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className={b.columns[j] === column ? "mono" : ""} style={b.columns[j] === column ? { background: "#fff1c9", fontWeight: 700 } : undefined}>{v === null ? <span className="muted">·</span> : String(v)}</td>)}</tr>)}</tbody>
              </table></div>
            </div>
          ))}
        </Card>
      )}
    </>
  );
}
