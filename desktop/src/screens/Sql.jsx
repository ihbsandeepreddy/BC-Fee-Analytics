import React, { useEffect, useRef, useState } from "react";
import { Header, Card, Btn, Badge, Msg, NeedEngagement } from "../ui.jsx";
import { api, count } from "../api.js";

const ORDER = ["helper", "silver", "bronze", "rejects", "loads"];
const KIND = { silver: "Typed reports", bronze: "As received", rejects: "Rejected rows", helper: "Helper views", loads: "Load register" };

export default function Sql({ go, engagement }) {
  const [schema, setSchema] = useState(null);
  const [q, setQ] = useState(() => localStorage.getItem("bcfee.sql") || "SELECT fee_month, fee_code, recomputed_fee, booked_fee, difference\nFROM v_fee_compare\nORDER BY abs(difference) DESC\nLIMIT 50");
  const [res, setRes] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [openT, setOpenT] = useState("");
  const [filter, setFilter] = useState("");
  const [history, setHistory] = useState(() => JSON.parse(localStorage.getItem("bcfee.sql.history") || "[]"));
  const ed = useRef(null);
  useEffect(() => { setSchema(null); if (engagement) api.sqlSchema(engagement).then(setSchema).catch((e) => setErr(e.message)); }, [engagement]);
  if (!engagement) return <><Header eyebrow="Tools" title="SQL workbench" /><NeedEngagement go={go} /></>;

  const run = async (exp = false) => {
    setErr(""); setBusy(exp ? "export" : "run"); localStorage.setItem("bcfee.sql", q);
    try {
      const r = await api.sql(engagement, q, exp);
      if (exp) setErr(""), setRes((old) => ({ ...(old || {}), saved: r }));
      else {
        setRes(r);
        const h = [q, ...history.filter((x) => x !== q)].slice(0, 12);
        setHistory(h); localStorage.setItem("bcfee.sql.history", JSON.stringify(h));
      }
    } catch (e) { setErr(e.message); }
    setBusy(false);
  };
  const insert = (text) => {
    const el = ed.current; if (!el) return;
    const [a, b] = [el.selectionStart, el.selectionEnd];
    const next = q.slice(0, a) + text + q.slice(b);
    setQ(next); requestAnimationFrame(() => { el.focus(); el.selectionStart = el.selectionEnd = a + text.length; });
  };
  const groups = {};
  (schema?.tables || []).filter((t) => !filter || t.name.includes(filter.toLowerCase())).forEach((t) => (groups[t.kind] = groups[t.kind] || []).push(t));

  return (
    <>
      <Header eyebrow="Tools" title="SQL workbench">
        <span className="muted small">Read-only: queries cannot change the loaded data</span>
      </Header>
      <div className="split stretch">
        <Card className="grow1" style={{ maxWidth: 320 }}>
          <h2>Tables</h2>
          <input type="search" placeholder="Filter tables" value={filter} onChange={(e) => setFilter(e.target.value)} />
          {!schema && !err && <div className="skeleton" style={{ height: 200 }} />}
          <div className="schema">
            {Object.entries(groups).sort((a, b) => ORDER.indexOf(a[0]) - ORDER.indexOf(b[0])).map(([kind, ts]) => (
              <div key={kind}>
                <div className="label" style={{ padding: "8px 10px 2px" }}>{KIND[kind] || kind}</div>
                {ts.map((t) => (
                  <div key={t.name}>
                    <button onClick={() => setOpenT(openT === t.name ? "" : t.name)} onDoubleClick={() => insert(t.name)} title="Click for columns, double-click to insert">
                      <span className="mono">{t.name}</span><span className="muted small">{t.columns.length}</span>
                    </button>
                    {openT === t.name && <div className="cols">{t.columns.map((c) => <button key={c.name} onClick={() => insert(c.name)} title={c.type}><span>{c.name}</span><span className="muted">{c.type.toLowerCase().slice(0, 10)}</span></button>)}</div>}
                  </div>
                ))}
              </div>
            ))}
          </div>
        </Card>
        <div className="grow2 stack" style={{ gap: 16 }}>
          <Card>
            <div className="between"><h2>Query</h2><span className="muted small">Ctrl + Enter runs</span></div>
            <textarea ref={ed} className="editor" rows={9} spellCheck={false} value={q} onChange={(e) => setQ(e.target.value)} aria-label="SQL query"
              onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); run(); } if (e.key === "Tab") { e.preventDefault(); insert("  "); } }} />
            <div className="between">
              <div className="chips">{(schema?.examples || []).map(([label, sql]) => <button key={label} className="chip" onClick={() => setQ(sql)}>{label}</button>)}</div>
              <div className="inline">
                <Btn kind="ghost" disabled={!!busy} onClick={() => run(true)}>{busy === "export" ? "Saving…" : "Save full result as CSV"}</Btn>
                <Btn disabled={!!busy} onClick={() => run()}>{busy === "run" ? "Running…" : "Run"}</Btn>
              </div>
            </div>
            {history.length > 1 && <details><summary className="muted small">Recent queries</summary><div className="stack" style={{ marginTop: 6 }}>{history.map((h, i) => <button key={i} className="check mono small" onClick={() => setQ(h)}>{h.replace(/\s+/g, " ").slice(0, 140)}</button>)}</div></details>}
            <Msg tone="err">{err}</Msg>
            {res?.saved && <Msg tone="ok">Saved {res.saved.file} in {res.saved.folder}</Msg>}
          </Card>
          {res?.columns && (
            <Card>
              <div className="between"><h2>Result</h2><div className="inline"><Badge tone="violet">{count(res.total)} row{res.total === 1 ? "" : "s"}</Badge><span className="muted small">{res.seconds}s{res.total > res.rows.length ? ` · showing ${count(res.rows.length)}` : ""}</span></div></div>
              <div className="table-wrap tall"><table>
                <thead><tr>{res.columns.map((c, i) => <th key={i} className={/INT|DEC|DOUBLE|FLOAT|BIGINT|HUGEINT/.test(res.types[i]) ? "r" : ""} title={res.types[i]}>{c}</th>)}</tr></thead>
                <tbody>{res.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} className={/INT|DEC|DOUBLE|FLOAT|BIGINT|HUGEINT/.test(res.types[j]) ? "r" : ""}>{v === null ? <span className="muted">NULL</span> : typeof v === "object" ? JSON.stringify(v) : String(v)}</td>)}</tr>)}</tbody>
              </table></div>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
