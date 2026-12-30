import React, { useEffect, useMemo, useState } from "react";
import { Header, Card, Btn, Stat, Msg, NeedEngagement, CategoryGap } from "../ui.jsx";
import { api, count, money, pct } from "../api.js";
import { Columns, Lines, HBars, Legend, ChartCard, PALETTE, short } from "../charts.jsx";

const TABS = [["fee", "BC fee"], ["tranche", "Fee computation"], ["portfolio", "Portfolio"], ["moves", "Month on month"], ["risk", "Audit risk"]];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const mon = (m) => { const [y, mm] = String(m).split("-"); return MONTHS[Number(mm) - 1] + " " + y.slice(2); };
const n = (v) => (v === null || v === undefined || v === "" ? null : Number(v));
const inr = (v) => (v === null || v === undefined ? "-" : "₹ " + short(v));
const bare = (s) => String(s || "").replace(/^F\d+\s+/, "");
const FEE_COLORS = { recomputed: "#3d5afe", booked: "#22b07d" };

export default function Analytics({ go, engagement, overview }) {
  const [d, setD] = useState(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState("fee");
  const [fee, setFee] = useState("");
  useEffect(() => { setD(null); if (engagement) api.portfolio(engagement).then(setD).catch((e) => setErr(e.message)); }, [engagement, overview?.loads, overview?.latest_run]);
  const derived = useMemo(() => {
    if (!d || !d.months?.length) return null;
    const months = d.months;
    const products = [...new Set(d.aum.map((r) => r.product))];
    const aumBy = products.map((p) => ({ name: p, values: months.map((m) => n(d.aum.find((r) => r.month === m && r.product === p)?.avg_std_aum) || 0) }));
    const feeMonths = [...new Set(d.fee_months.map((r) => r.month))].sort();
    const codes = [...new Set(d.fee_months.map((r) => r.fee_code))].sort();
    const pick = (m, key) => d.fee_months.filter((r) => r.month === m && (!fee || r.fee_code === fee)).reduce((a, r) => a + (n(r[key]) || 0), 0);
    const feeSeries = [
      { name: "Recomputed", color: FEE_COLORS.recomputed, values: feeMonths.map((m) => pick(m, "recomputed")) },
      { name: "Booked", color: FEE_COLORS.booked, values: feeMonths.map((m) => pick(m, "booked")) },
    ];
    const diff = feeMonths.map((m) => pick(m, "difference"));
    const collectors = [...new Set(d.coll90.map((r) => r.collected_by))];
    const collMonths = [...new Set(d.coll90.map((r) => r.month))].sort();
    const collBy = collectors.map((c, i) => ({ name: c, color: PALETTE[i % PALETTE.length], values: collMonths.map((m) => n(d.coll90.find((r) => r.month === m && r.collected_by === c)?.amount) || 0) }));
    const npaProducts = [...new Set(d.npa.map((r) => r.product))];
    const npaBy = npaProducts.map((p) => ({ name: p, values: months.map((m) => n(d.npa.find((r) => r.month === m && r.product === p)?.npa_pct)) }));
    return { months, aumBy, feeMonths, codes, feeSeries, diff, collBy, collMonths, npaBy };
  }, [d, fee]);

  const title = "MIS and Charts";
  if (!engagement) return <><Header eyebrow="Step 9" title={title} /><NeedEngagement go={go} /></>;
  if (!d) return <><Header eyebrow="Step 9" title={title} />{err ? <Msg tone="err">{err}</Msg> : <><Slow /><div className="grid3">{[0, 1, 2].map((i) => <div key={i} className="skeleton" style={{ height: 120 }} />)}</div></>}</>;
  if (!d.months.length) return <><Header eyebrow="Step 9" title={title} /><Card><b>No portfolio file loaded yet.</b><span className="muted">The fee recompute and the portfolio charts read report 1 (Portfolio file); the fee comparison also needs report GL (Fee ledger and invoices).</span><div><Btn onClick={() => go("load")}>Go to Load data</Btn></div></Card></>;

  const k = d.kpis || {};
  const { months, aumBy, feeMonths, codes, feeSeries, diff, collBy, collMonths, npaBy } = derived;
  const ml = months.map(mon);
  const streams = Object.fromEntries(d.fees.map((f) => [f.fee_code, f.stream]));
  const byType = d.by_type || [];

  return (
    <>
      <Header eyebrow="Step 9" title={title} step="analytics" go={go} sub={<>The BC fee recomputed from the fee grid (F1 to F9) against the fee booked in the GL, and the portfolio that drives it. The same figures are on the <b>BC fee schedule</b>, <b>BC fee computation</b> and <b>Summary</b> sheets of the analytics workbook.</>}>
        <span className="muted">Latest month {mon(d.latest_month)} · {months.length} months</span>
      </Header>
      <CategoryGap engagement={engagement} go={go} version={overview} />
      <div className="grid3" style={{ gridTemplateColumns: "repeat(auto-fit,minmax(200px,1fr))" }}>
        <Stat tone="violet" label="BC fee recomputed" value={inr(k.recomputed)} sub={n(k.dup_rows) ? `Every row counted. Each loan once: ${inr(k.recomputed_once)}` : k.booked === null ? "Every month loaded, F1 to F9" : "Months with a booking, F1 to F9"} />
        <Stat tone="lime" label="BC fee booked" value={k.booked === null ? "Not loaded" : inr(k.booked)} sub="Fee ledger (report GL)" />
        <Stat tone={Math.abs(n(k.difference) || 0) > 0 ? "dark" : "white"} label="Booked minus recomputed" value={k.difference === null ? "-" : inr(k.difference)} sub={k.difference_pct === null || k.difference_pct === undefined ? "No booking loaded" : `${pct(k.difference_pct, 2)} of booked`} />
        <Stat label="Standard AUM (average)" value={inr(k.std_aum)} sub={`${count(k.loans)} loans · POS ${inr(k.pos)}`} />
        <Stat label="Highest 90+ DPD %" value={pct(k.npa_pct, 2)} sub={`By product, ${mon(d.latest_month)}: drives the performance fee slab`} />
      </div>
      <div className="chips" role="tablist">{TABS.map(([id, label]) => <button key={id} role="tab" aria-selected={tab === id} className={"chip" + (tab === id ? " on" : "")} onClick={() => setTab(id)}>{label}</button>)}</div>

      {tab === "fee" && (
        <div className="grid2" key="fee">
          <ChartCard className="span2" title="Fee recomputed vs booked by stream" sub="Over the months with a booking. Orange: the difference is above 1% of booked.">
            <div className="table-wrap">
              <table>
                <thead><tr><th>Fee</th><th>Stream</th><th className="r">Recomputed</th><th className="r">Each loan once</th><th className="r">Booked</th><th className="r">Difference</th><th className="r">% of booked</th><th className="r">Months off</th></tr></thead>
                <tbody>{d.fees.map((f) => (
                  <tr key={f.fee_code} className={"click" + (fee === f.fee_code ? " on" : "")} tabIndex={0} onClick={() => setFee(fee === f.fee_code ? "" : f.fee_code)} onKeyDown={(e) => e.key === "Enter" && setFee(fee === f.fee_code ? "" : f.fee_code)}>
                    <td><b>{f.fee_code}</b></td><td>{bare(f.stream)}</td><td className="r">{money(f.recomputed)}</td><td className="r" title={f.dup_note || undefined}>{money(f.recomputed_once)}</td><td className="r">{money(f.booked)}</td>
                    <td className="r" style={{ color: Math.abs(n(f.difference_pct) || 0) > 1 ? "#d9480f" : undefined }}>{money(f.difference)}</td>
                    <td className="r">{pct(f.difference_pct, 2)}</td><td className="r">{count(f.months_with_difference)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
            <p className="muted small" style={{ margin: 0 }}>Click a stream to chart it alone below.</p>
          </ChartCard>
          <ChartCard title={fee ? `${fee} ${bare(streams[fee])}: recomputed vs booked` : "All streams: recomputed vs booked"} sub="By fee month">
            <Columns labels={feeMonths.map(mon)} series={feeSeries} title="Fee by month" />
            <Legend items={feeSeries} />
          </ChartCard>
          <ChartCard title="Difference by month" sub="Booked minus recomputed; above zero = the BC was paid more than the grid gives">
            <Lines labels={feeMonths.map(mon)} series={[{ name: "Difference", values: diff, color: "#ff7a3d" }]} min0={false} title="Difference" />
          </ChartCard>
          <ChartCard title="Recomputed fee by stream" sub="Share of the recomputed fee">
            <HBars rows={d.fees.map((f) => ({ label: `${f.fee_code} ${bare(f.stream)}`, value: n(f.recomputed) || 0, note: `Booked ${short(f.booked)}` }))} fmt={inr} />
          </ChartCard>
          {codes.length === 0 && <Card><b>No fee bookings loaded.</b><span className="muted">Load report GL (Fee ledger and invoices) to compare.</span></Card>}
        </div>
      )}

      {tab === "tranche" && <FeeComputation engagement={engagement} stamp={overview?.loads} />}

      {tab === "moves" && <MonthOnMonth engagement={engagement} stamp={overview?.loads} go={go} />}

      {tab === "portfolio" && (
        <div className="grid2" key="portfolio">
          <ChartCard title="Average Standard AUM by product" sub="The base for F1, F3 and F7 (0-90 DPD, not written off)"><Columns labels={ml} series={aumBy} stacked title="Standard AUM" fmt={inr} /><Legend items={aumBy.map((s) => s.name)} /></ChartCard>
          <ChartCard title="Product mix" sub={`Share of principal outstanding, ${mon(d.latest_month)}`}><HBars rows={d.products.map((p) => ({ label: p.product, value: p.share_pct, note: `${inr(p.pos)} · ${count(p.loans)} loans` }))} fmt={(v) => pct(v)} /></ChartCard>
          <ChartCard title="Principal outstanding by days past due" sub={mon(d.latest_month)}>
            <Columns labels={d.dpd.map((b) => b.bucket)} series={[{ name: "POS", values: d.dpd.map((b) => n(b.pos)) }]} title="DPD mix" fmt={inr} />
          </ChartCard>
          {npaBy.length > 0 && <ChartCard title="90+ DPD % by product" sub="The ratio behind the performance fee slabs (F3)"><Lines labels={ml} series={npaBy} fmt={(v) => pct(v, 2)} yfmt={(v) => v.toFixed(1) + "%"} title="90+ DPD trend" /><Legend items={npaBy.map((s) => s.name)} /></ChartCard>}
          {collBy.length > 0 && <ChartCard title="Receipts on loans over 90 DPD" sub="The F2 collection fee base, by who collected"><Columns labels={collMonths.map(mon)} series={collBy} stacked title="Receipts over 90 DPD" fmt={inr} /><Legend items={collBy} /></ChartCard>}
          {d.complaints.length > 0 && <ChartCard title="Complaints as % of customers" sub="By quarter, with the F9 clawback slab"><Columns labels={d.complaints.map((q) => q.quarter)} series={[{ name: "Complaints %", values: d.complaints.map((q) => n(q.complaints_pct)), color: "#ff6fa8" }]} fmt={(v) => pct(v, 3)} yfmt={(v) => v.toFixed(2) + "%"} title="Complaint rate" />
            <p className="muted small" style={{ margin: 0 }}>{d.complaints.map((q) => `${q.quarter}: slab ${q.slab ?? "-"}, deduction ${pct(q.deduction_pct, 0)}`).join(" · ")}</p></ChartCard>}
        </div>
      )}

      {tab === "risk" && (
        byType.length ? (
          <div className="grid2" key="risk">
            <ChartCard title="Exceptions by type of analytics" sub="Latest run, Basic Analytics then Fraud Risk Analytics, in program order"><Columns labels={byType.map((g) => g.code)} series={[{ name: "Open", values: byType.map((g) => n(g.open) || 0), color: "#ff6fa8" }, { name: "Dispositioned", values: byType.map((g) => (n(g.exceptions) || 0) - (n(g.open) || 0)), color: "#b9b4cc" }]} stacked fmt={count} title="Exceptions by type" /><Legend items={[{ name: "Open", color: "#ff6fa8" }, { name: "Dispositioned", color: "#b9b4cc" }]} /><p className="muted small" style={{ margin: 0 }}>{byType.map((g) => `${g.code} ${g.type.replace(/^[A-Z0-9]+\.\s*/, "")}`).join(" · ")}</p></ChartCard>
            <ChartCard title="Amount at risk by type" sub="Sum of the exceptions' amounts at risk"><HBars rows={byType.filter((g) => n(g.amount_at_risk) > 0).map((g) => ({ label: `${g.code} ${g.type.replace(/^[A-Z0-9]+\.\s*/, "")}`, value: n(g.amount_at_risk) }))} fmt={inr} /></ChartCard>
            <ChartCard title="Tests with exceptions by type" sub="Tests run and tests with at least one exception"><HBars rows={byType.map((g) => ({ label: `${g.sheet.toUpperCase() === "A4A" ? "Basic" : "Fraud"} ${g.code}`, value: n(g.with_exceptions) || 0, note: `${g.run} of ${g.tests} run · ${count(g.exceptions)} exceptions` }))} fmt={count} color="linear-gradient(90deg,#2ec4d6,#3d5afe)" /></ChartCard>
          </div>
        ) : <Card><b>No exceptions to chart yet.</b><span className="muted">Run the tests to see where the risk sits.</span><div><Btn onClick={() => go("run")}>Go to Run tests</Btn></div></Card>
      )}
    </>
  );
}

const CELL = {
  month: (v) => (v ? mon(v) : ""), text: (v) => v ?? "", int: (v) => count(v), amount: (v) => (v === null || v === undefined ? "" : Math.round(Number(v)).toLocaleString("en-IN")),
  num: (v) => (v === null || v === undefined ? "" : Number(v).toFixed(2)),
};

// The tables of the workbook's Month on month sheet, with a trend where a table has months.
function MonthOnMonth({ engagement, stamp, go }) {
  const [t, setT] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => { let live = true; setT(null); setErr(""); api.moves(engagement).then((r) => live && setT(r)).catch((e) => live && setErr(e.message)); return () => { live = false; }; }, [engagement, stamp]);
  if (err) return <Msg tone="err">{err}</Msg>;
  if (!t) return <><Slow /><div className="skeleton" style={{ height: 240 }} /></>;
  const at = Object.fromEntries(t.tables.map((x) => [x.key, x]));
  const trend = (key, value) => {
    const rows = at[key]?.rows || [];
    const ms = [...new Set(rows.map((r) => r[0]))].sort();
    const names = [...new Set(rows.map((r) => r[1]))].slice(0, 6);
    return { labels: ms.map(mon), series: names.map((name) => ({ name, values: ms.map((m) => n(rows.find((r) => r[0] === m && r[1] === name)?.[value])) })) };
  };
  const aum = trend("aum", 8), npa = trend("npa_product", 5);
  return (
    <div className="stack" key="moves">
      {t.months.length < 2 && <Card><b>Only one month is loaded.</b><span className="muted">Load the Portfolio file of at least one more month to compare. The disbursement trend below reads the dates in one file.</span><div><Btn onClick={() => go("load")}>Load data</Btn></div></Card>}
      {aum.labels.length > 1 && <div className="grid2">
        <ChartCard title="Closing Standard AUM by product" sub="From the second month loaded"><Lines labels={aum.labels} series={aum.series} fmt={inr} title="Standard AUM" /><Legend items={aum.series.map((s) => s.name)} /></ChartCard>
        <ChartCard title="90+ DPD % by product" sub="Share of the live book"><Lines labels={npa.labels} series={npa.series} fmt={(v) => pct(v, 2)} yfmt={(v) => v.toFixed(1) + "%"} title="90+ DPD %" /><Legend items={npa.series.map((s) => s.name)} /></ChartCard>
      </div>}
      {t.tables.map((x) => (
        <ChartCard key={x.key} title={x.title} sub={x.note + (x.cols.some(([, k]) => k === "amount") ? " Amounts in ₹." : "")}>
          <div className="table-wrap" style={{ maxHeight: 420 }}>
            <table>
              <thead><tr>{x.cols.map(([h, k]) => <th key={h} className={k === "text" || k === "month" ? "" : "r"}>{h}</th>)}</tr></thead>
              <tbody>{x.rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j} style={{ whiteSpace: "nowrap" }} className={["text", "month"].includes(x.cols[j][1]) ? "" : "r"}>{CELL[x.cols[j][1]](v)}</td>)}</tr>)}</tbody>
            </table>
          </div>
        </ChartCard>
      ))}
    </div>
  );
}

// Said only when a screen takes long: the fee tables of a full book are made once.
function Slow() {
  const [on, setOn] = useState(false);
  useEffect(() => { const id = setTimeout(() => setOn(true), 4000); return () => clearTimeout(id); }, []);
  return on ? <Msg tone="info">Preparing the fee tables. This is done once after a load or a change of categories and can take a few minutes on a large file; the page opens by itself.</Msg> : null;
}

const MONEY_KEYS = new Set(["disbursed", "opening_std", "closing_std", "avg_std", "gnpa_pos", "wo_pos", "pos_90", "base_fee", "perf_fee", "total_fee", "dup_pos", "dup_fee"]);
const COUNT_KEYS = new Set(["loans", "days", "dup_loans", "dup_rows"]);
const VERSIONS = [["every", "Every row"], ["once", "Each loan once"]];
const PCT_KEYS = new Set(["dpd90_pct", "base_pct", "perf_pct"]);

function FeeComputation({ engagement, stamp }) {
  const [month, setMonth] = useState("");
  const [t, setT] = useState(null);
  const [err, setErr] = useState("");
  const [q, setQ] = useState("");
  const [version, setVersion] = useState("every");
  useEffect(() => { setT(null); }, [engagement, month, stamp]);
  useEffect(() => {
    let live = true;
    const id = setTimeout(() => {
      setErr("");
      api.feeTranches(engagement, month, q.trim(), version).then((r) => live && setT(r)).catch((e) => live && setErr(e.message));
    }, q ? 400 : 0);
    return () => { live = false; clearTimeout(id); };
  }, [engagement, month, stamp, q, version]);
  if (err) return <Msg tone="err">{err}</Msg>;
  if (!t) return <><Slow /><div className="skeleton" style={{ height: 240 }} /></>;
  if (!t.count) return <Card><b>No tranches for this month.</b><span className="muted">The computation needs report 1 (Portfolio file) and report 2 (Disbursements).</span></Card>;
  const cols = t.columns;
  const tot = t.totals || {};
  const cell = (k, v) => (v === null || v === undefined ? "-" : MONEY_KEYS.has(k) ? money(v) : PCT_KEYS.has(k) ? pct(v, 2) : k === "disb_month" ? mon(String(v).slice(0, 7)) : COUNT_KEYS.has(k) ? count(v) : v);
  const shown = t.rows;
  const dup = t.duplicates || {};
  return (
    <div className="grid2" key="tranche">
      <Card className="span2">
        <div className="row" style={{ gap: 14, flexWrap: "wrap", alignItems: "center" }}>
          <div className="chips" role="tablist" aria-label="Version of the fee">{VERSIONS.map(([id, label]) => <button key={id} role="tab" aria-selected={version === id} className={"chip" + (version === id ? " on" : "")} onClick={() => setVersion(id)}>{label}: {inr(t.fees?.[id])}</button>)}</div>
          <span className="muted small">{dup.rows ? `${count(dup.loans)} loans are repeated as exact copies: ${count(dup.rows)} extra rows, ${inr(dup.pos)} closing POS. The workbook has both versions.` : "No loan is repeated as an exact copy this month, so both versions agree."}</span>
        </div>
      </Card>
      <div className="grid3 span2" style={{ gridTemplateColumns: "repeat(auto-fit,minmax(190px,1fr))" }}>
        <Stat tone="violet" label="Average Standard AUM" value={inr(tot.avg_std)} sub="(previous + this month's Standard POS) / 2" />
        <Stat label="Base fee" value={inr(tot.base_fee)} sub="Avg Std AUM x base rate x days / 365" />
        <Stat label="Performance fee" value={inr(tot.perf_fee)} sub="Table I slab on each tranche's 90+ DPD %" />
        <Stat tone="lime" label="Total BC fee" value={inr(tot.total_fee)} sub={`${count(t.count)} tranches · ${mon(String(t.month).slice(0, 7))}`} />
      </div>
      <ChartCard className="span2" title="BC fee computation by tranche" sub="Tranche = one branch's loans disbursed in one month. Only Standard POS earns the fee (NPA and written-off excluded); 90+ DPD % = (GNPA POS + written-off POS) / total loan amount.">
        <div className="row" style={{ gap: 10, flexWrap: "wrap", alignItems: "center" }}>
          <label className="muted small">Month <select value={t.month ? String(t.month).slice(0, 10) : ""} onChange={(e) => setMonth(e.target.value)}>{t.months.map((m) => <option key={m} value={String(m).slice(0, 10)}>{mon(String(m).slice(0, 7))}</option>)}</select></label>
          <input placeholder="Filter by product, branch or month" value={q} onChange={(e) => setQ(e.target.value)} style={{ minWidth: 240 }} />
          <span className="muted small">{t.matching > shown.length ? `First ${count(shown.length)} of ${count(t.matching)} tranches; the workbook has all of them.` : `${count(t.matching)} tranches`}</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead><tr>{cols.map((c) => <th key={c.key} className={MONEY_KEYS.has(c.key) || PCT_KEYS.has(c.key) || COUNT_KEYS.has(c.key) ? "r" : ""}>{c.label}</th>)}</tr></thead>
            <tbody>{shown.map((r, i) => <tr key={i}>{cols.map((c) => <td key={c.key} className={MONEY_KEYS.has(c.key) || PCT_KEYS.has(c.key) || COUNT_KEYS.has(c.key) ? "r" : ""}>{cell(c.key, r[c.key])}</td>)}</tr>)}</tbody>
            <tfoot><tr>{cols.map((c, i) => <td key={c.key} className={MONEY_KEYS.has(c.key) || c.key === "loans" ? "r" : ""}><b>{i === 0 ? "Total" : MONEY_KEYS.has(c.key) || c.key === "loans" ? cell(c.key, tot[c.key]) : ""}</b></td>)}</tr></tfoot>
          </table>
        </div>
      </ChartCard>
    </div>
  );
}
