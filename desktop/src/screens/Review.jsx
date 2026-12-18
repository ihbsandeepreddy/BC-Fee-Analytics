import React, { useEffect, useMemo, useState } from "react";
import { Header, Card, Btn, Badge, Field, Msg, Stat, NeedEngagement, NeedRun, plural } from "../ui.jsx";
import { api, count, money } from "../api.js";
import { short } from "../charts.jsx";

const inr = (v) => (v === null || v === undefined ? "-" : "₹ " + short(v));

const TABS = [["signoff", "Sign-off"], ["notes", "Review notes"], ["fees", "BC fee schedule"], ["types", "Summary by type"], ["trail", "Audit trail"]];
const when = (t) => (t ? String(t).slice(0, 16).replace("T", " ") : "");
const who = (x) => (x ? `${x.name} · ${when(x.at)}${x.stale ? " (earlier run)" : ""}` : "");

export default function Review({ go, engagement, runId }) {
  const [tab, setTab] = useState("signoff");
  const [data, setData] = useState(null);
  const [sched, setSched] = useState(null);
  const [msg, setMsg] = useState(["", ""]);
  const [name, setName] = useState(() => localStorage.getItem("bcfee.reviewer") || "");
  const [sel, setSel] = useState({});
  const [q, setQ] = useState("");
  const [only, setOnly] = useState("");
  const [note, setNote] = useState({ ref: "", text: "" });
  const [reply, setReply] = useState({});
  const load = () => api.review(engagement, runId).then(setData).catch((e) => setMsg(["err", e.message]));
  useEffect(() => { if (engagement && runId) { load(); setSched(null); } }, [engagement, runId]);
  useEffect(() => { if ((tab === "fees" || tab === "types") && !sched && engagement) api.schedules(engagement, runId).then(setSched).catch((e) => setMsg(["err", e.message])); }, [tab, sched, engagement, runId]);
  useEffect(() => { localStorage.setItem("bcfee.reviewer", name); }, [name]);
  const rows = useMemo(() => {
    const t = q.toLowerCase();
    return (data?.checks || []).filter((c) => c.status !== "Not started"
      && (!t || c.ref.toLowerCase().includes(t) || c.title.toLowerCase().includes(t))
      && (!only || (only === "unprepared" && !(c.preparer && !c.preparer.stale)) || (only === "unreviewed" && c.preparer && !(c.reviewer && !c.reviewer.stale)) || (only === "notes" && c.open_notes > 0)));
  }, [data, q, only]);
  if (!engagement) return <><Header eyebrow="Step 10" title="Review and sign-off" /><NeedEngagement go={go} /></>;
  if (!runId) return <><Header eyebrow="Step 10" title="Review and sign-off" /><NeedRun go={go} /></>;
  const refs = Object.keys(sel).filter((k) => sel[k]);
  const act = async (p, ok) => {
    setMsg(["", ""]);
    try {
      const r = await p;
      const refused = Object.entries(r?.refused || {});
      setMsg(refused.length ? ["err", `${ok(r)} Not signed: ${refused.slice(0, 6).map(([k, v]) => `${k} (${v})`).join("; ")}${refused.length > 6 ? ` and ${refused.length - 6} more` : ""}.`] : ["ok", ok(r)]);
      setSel({}); load();
    } catch (e) { setMsg(["err", e.message]); }
  };
  const sign = (role, withdraw = false) => act(api.reviewSign(engagement, { refs, role, name, run_id: runId, withdraw }),
    (r) => withdraw ? `Withdrew the ${role} sign-off on ${plural((r.unsigned || refs).length, "test")}.` : `Signed ${plural(r.signed.length, "test")} as ${role}.`);
  const s = data?.summary;
  return (
    <>
      <Header eyebrow="Step 10" title="Review and sign-off">
        Preparer and reviewer sign-off on each test (SA 220, SA 230), review notes, the BC fee schedule and the engagement's audit trail.
      </Header>
      {s && (
        <div className="grid4 stats">
          <Stat label="Tests run" value={count(s.analytics)} />
          <Stat tone="lime" label="Prepared" value={count(s.prepared)} sub={`${Math.round((s.prepared * 100) / Math.max(s.analytics, 1))}% signed by the preparer`} />
          <Stat tone="dark" label="Reviewed" value={count(s.reviewed)} sub={`${Math.round((s.reviewed * 100) / Math.max(s.analytics, 1))}% signed by the reviewer`} />
          <Stat tone={s.open_notes ? "orange" : "white"} label="Open review notes" value={count(s.open_notes)} />
          {data?.threshold !== undefined && <Stat label="Threshold" value={"₹ " + Number(data.threshold).toLocaleString("en-IN")} sub="50% of performance materiality, from Analytics settings" />}
        </div>
      )}
      <div className="chips" role="tablist">
        {TABS.map(([id, label]) => <button key={id} role="tab" aria-selected={tab === id} className={"chip" + (tab === id ? " dark" : "")} onClick={() => setTab(id)}>{label}</button>)}
      </div>
      <Msg tone={msg[0]}>{msg[1]}</Msg>
      {tab === "signoff" && (
        <Card>
          <div className="grid4">
            <Field id="rv-name" label="Your name or initials"><input id="rv-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. SR" /></Field>
            <Field id="rv-q" label="Find"><input id="rv-q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ref or test" /></Field>
            <Field id="rv-only" label="Show">
              <select id="rv-only" value={only} onChange={(e) => setOnly(e.target.value)}>
                <option value="">All tests</option><option value="unprepared">Not yet prepared</option><option value="unreviewed">Prepared, not reviewed</option><option value="notes">With open notes</option>
              </select>
            </Field>
          </div>
          <div className="between small">
            <label className="check small"><input type="checkbox" checked={rows.length > 0 && rows.every((r) => sel[r.ref])} onChange={(e) => setSel(e.target.checked ? Object.fromEntries(rows.map((r) => [r.ref, true])) : {})} />Select all shown ({count(rows.length)})</label>
            <span>
              <Btn kind="lime" disabled={!refs.length || !name.trim()} onClick={() => sign("preparer")}>Sign as preparer</Btn>{" "}
              <Btn kind="dark" disabled={!refs.length || !name.trim()} onClick={() => sign("reviewer")}>Sign as reviewer</Btn>{" "}
              <Btn kind="ghost" disabled={!refs.length || !name.trim()} onClick={() => sign("reviewer", true)}>Withdraw review</Btn>{" "}
              <Btn kind="ghost" disabled={!refs.length || !name.trim()} onClick={() => sign("preparer", true)}>Withdraw preparation</Btn>
            </span>
          </div>
          <p className="muted small">Reviewer and preparer must be different people. A test with an open review note can't be marked reviewed, and sign-offs from an earlier run need signing again.</p>
          <table className="mini wide">
            <thead><tr><th /><th>Ref</th><th>Test</th><th>Status</th><th className="r">High</th><th className="r">Open</th><th>Prepared</th><th>Reviewed</th><th className="r">Notes</th></tr></thead>
            <tbody>{rows.map((c) => (
              <tr key={c.ref}>
                <td><input type="checkbox" aria-label={"Select " + c.ref} checked={!!sel[c.ref]} onChange={(e) => setSel({ ...sel, [c.ref]: e.target.checked })} /></td>
                <td className="nw"><b>{c.ref}</b></td><td>{c.title}</td><td className="small">{c.status}</td>
                <td className="r">{c.high || ""}</td><td className="r">{c.open || ""}</td>
                <td className="small">{c.preparer ? <Badge tone={c.preparer.stale ? "orange" : "lime"}>{who(c.preparer)}</Badge> : ""}</td>
                <td className="small">{c.reviewer ? <Badge tone={c.reviewer.stale ? "orange" : "lime"}>{who(c.reviewer)}</Badge> : ""}</td>
                <td className="r">{c.open_notes ? <button className="plain" onClick={() => { setTab("notes"); }}><Badge tone="orange">{c.open_notes}</Badge></button> : ""}</td>
              </tr>))}</tbody>
          </table>
        </Card>
      )}
      {tab === "notes" && (
        <div className="split">
          <Card className="grow2">
            {(data?.notes || []).length === 0 && <p className="muted">No review notes yet.</p>}
            <div className="stack list">
              {(data?.notes || []).slice().reverse().map((n) => (
                <div key={n.id} className="row" style={{ alignItems: "flex-start" }}>
                  <div className="grow">
                    <b>{n.ref || "General"}</b> <Badge tone={n.status === "open" ? "orange" : "lime"}>{n.status === "open" ? "Open" : "Cleared"}</Badge>
                    <div>{n.text}</div>
                    <div className="muted small">Raised by {n.raised_by} · {when(n.raised_at)}</div>
                    {n.response && <div className="small"><b>Response:</b> {n.response}{n.responded_by ? ` (${n.responded_by})` : ""}</div>}
                    {n.cleared_at && <div className="muted small">Cleared by {n.cleared_by} · {when(n.cleared_at)}</div>}
                    {n.status === "open" && (
                      <div className="between small">
                        <input aria-label="Response" value={reply[n.id] || ""} onChange={(e) => setReply({ ...reply, [n.id]: e.target.value })} placeholder="Preparer's response" />
                        <span>
                          <Btn kind="ghost" disabled={!name.trim() || !(reply[n.id] || "").trim()} onClick={() => act(api.reviewNote(engagement, { action: "respond", id: n.id, response: reply[n.id], name }), () => "Response saved.")}>Respond</Btn>{" "}
                          <Btn kind="lime" disabled={!name.trim()} onClick={() => act(api.reviewNote(engagement, { action: "clear", id: n.id, response: reply[n.id] || null, name }), () => "Note cleared.")}>Clear</Btn>
                        </span>
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </Card>
          <section className="card dark grow1">
            <b>Raise a review note</b>
            <Field id="nt-name" label="Your name or initials"><input id="nt-name" value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Field id="nt-ref" label="Test (blank for a general note)">
              <select id="nt-ref" value={note.ref} onChange={(e) => setNote({ ...note, ref: e.target.value })}>
                <option value="">General</option>{(data?.checks || []).map((c) => <option key={c.ref} value={c.ref}>{c.ref} · {c.title}</option>)}
              </select>
            </Field>
            <Field id="nt-text" label="Note"><textarea id="nt-text" rows={4} value={note.text} onChange={(e) => setNote({ ...note, text: e.target.value })} placeholder="What the preparer should do or explain" /></Field>
            <Btn kind="lime" disabled={!name.trim() || !note.text.trim()} onClick={() => act(api.reviewNote(engagement, { action: "raise", ref: note.ref || null, text: note.text, name, run_id: runId }), () => { setNote({ ref: note.ref, text: "" }); return "Review note raised."; })}>Raise note</Btn>
          </section>
        </div>
      )}
      {(tab === "fees" || tab === "types") && (!sched ? <div className="skeleton" style={{ height: 240 }} /> : tab === "fees" ? <FeeSchedule d={sched} /> : <TypeSummary d={sched} />)}
      {tab === "trail" && (
        <Card>
          <p className="muted small">A permanent record of runs, exports, settings, dispositions, sign-offs and review notes. Showing the latest {count((data?.trail || []).length)} of {count(data?.trail_total || 0)}.</p>
          <table className="mini wide">
            <thead><tr><th>When (UTC)</th><th>Event</th><th>By</th><th>Details</th><th>Windows user</th></tr></thead>
            <tbody>{(data?.trail || []).map((ev) => {
              const { id, at, event, name: n, os_user, ...rest } = ev;
              return <tr key={id}><td className="small">{when(at)}</td><td>{String(event).replace(/_/g, " ")}</td><td>{n || ""}</td>
                <td className="small">{Object.entries(rest).filter(([, v]) => v !== null && v !== "").map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join("; ").slice(0, 300)}</td><td className="small">{os_user}</td></tr>;
            })}</tbody>
          </table>
        </Card>
      )}
    </>
  );
}

const pct = (v) => (v === null || v === undefined ? "-" : Number(v).toFixed(2) + "%");
const Table = ({ head, rows, total }) => (
  <table className="mini wide">
    <thead><tr>{head.map((h, i) => <th key={i} className={i > 1 ? "r" : ""}>{h}</th>)}</tr></thead>
    <tbody>
      {rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={j > 1 ? "r" : ""}>{c}</td>)}</tr>)}
      {total && <tr className="tot">{total.map((c, j) => <td key={j} className={j > 1 ? "r" : ""}><b>{c}</b></td>)}</tr>}
    </tbody>
  </table>
);
const sum = (rows, k) => rows.reduce((p, r) => p + Number(r[k] || 0), 0);
const status = (r) => <Badge tone={r.status === "Done" ? "lime" : "orange"}>{r.status}</Badge>;

function FeeSchedule({ d }) {
  const f = d.by_fee;
  const diff = sum(f, "difference");
  const booked = sum(f, "booked");
  return (
    <div className="stack">
      <div className="grid4 stats">
        <Stat tone="violet" label="Recomputed fee" value={inr(sum(f, "recomputed"))} sub={`${d.period_start || "-"} to ${d.period_end || "-"}`} />
        <Stat tone="lime" label="Booked fee" value={inr(booked)} sub="GL fee bookings" />
        <Stat tone={Math.abs(diff) > Number(d.threshold || 0) ? "orange" : "white"} label="Booked minus recomputed" value={inr(diff)} sub={`Threshold ${money(d.threshold)}`} />
        <Stat label="Streams with open exceptions" value={count(f.filter((r) => r.open > 0).length)} sub={`of ${f.length} fee streams`} />
      </div>
      <Card>
        <h2>BC fee schedule, F1 to F9</h2>
        <p className="sub">Per fee stream: the fee recomputed from the grid against the fee booked, and the Basic Analytics and Fraud Risk Analytics tests intended for it. Tests for all fees are under Summary by type. The same table is on the Summary and BC fee schedule sheets of the analytics workbook.</p>
        <Table head={["Fee", "Stream", "Recomputed", "Booked", "Difference", "Tests", "Run", "Exceptions", "Open", "Status"]}
          rows={f.map((r) => [<b key="c">{r.fee_code}</b>, <span key="s" title={r.tests_list}>{String(r.stream || "").replace(/^F\d+\s+/, "")}</span>, money(r.recomputed), money(r.booked), money(r.difference), count(r.tests), count(r.run), count(r.exceptions), count(r.open), status(r)])}
          total={["Total", "", money(sum(f, "recomputed")), money(booked), money(diff), count(sum(f, "tests")), count(sum(f, "run")), count(sum(f, "exceptions")), count(sum(f, "open")), ""]} />
        <p className="muted small" style={{ margin: 0 }}>Hover a stream for its tests. Not run for want of data: {f.filter((r) => r.not_run).map((r) => `${r.fee_code} (${r.not_run})`).join("; ") || "none"}.</p>
      </Card>
    </div>
  );
}

function TypeSummary({ d }) {
  const t = d.by_type;
  return (
    <Card>
      <h2>Summary by type of analytics</h2>
      <p className="sub">Basic Analytics (10 types of analytics) and Fraud Risk Analytics (FBF, FSB, FEF), in program order.</p>
      <Table head={["Program", "Type of analytics", "Tests", "Run", "No data", "With exceptions", "Exceptions", "Open", "Amount at risk", "Status"]}
        rows={t.map((r) => [r.program || r.sheet, r.type, count(r.tests), count(r.run), count(r.no_data), count(r.with_exceptions), count(r.exceptions), count(r.open), money(r.amount_at_risk), status(r)])}
        total={["Total", "", count(sum(t, "tests")), count(sum(t, "run")), count(sum(t, "no_data")), count(sum(t, "with_exceptions")), count(sum(t, "exceptions")), count(sum(t, "open")), money(sum(t, "amount_at_risk")), ""]} />
    </Card>
  );
}
