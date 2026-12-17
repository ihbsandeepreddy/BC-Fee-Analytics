// Small SVG chart kit: columns (grouped or stacked), lines, horizontal bars, a heat table
// and a radial gauge. Every chart has a title for screen readers and hover tooltips.
import React from "react";

export const PALETTE = ["#3d5afe", "#22b07d", "#ff7a3d", "#ffc93c", "#ff6fa8", "#8b6cf0", "#5d5873", "#2ec4d6"];
const W = 640;

const niceMax = (v) => {
  if (!(v > 0)) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  const m = v / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
};
export const short = (v) => {
  const n = Number(v);
  if (!Number.isFinite(n)) return "-";
  const a = Math.abs(n);
  if (a >= 1e7) return (n / 1e7).toLocaleString("en-IN", { maximumFractionDigits: 1 }) + " Cr";
  if (a >= 1e5) return (n / 1e5).toLocaleString("en-IN", { maximumFractionDigits: 1 }) + " L";
  if (a >= 1e3) return (n / 1e3).toLocaleString("en-IN", { maximumFractionDigits: 1 }) + " K";
  return n.toLocaleString("en-IN", { maximumFractionDigits: 1 });
};

// items: names, or the chart's series ({name, color}) so the swatches match the marks.
export function Legend({ items }) {
  return <div className="legend">{items.map((it, i) => { const name = typeof it === "string" ? it : it.name; const c = (typeof it === "object" && it.color) || PALETTE[i % PALETTE.length]; return <span key={name}><i style={{ background: c }} />{name}</span>; })}</div>;
}

// labels: x categories; series: [{name, values}] ; stacked: stack values; fmt: tooltip value format
export function Columns({ labels, series, stacked = false, height = 260, fmt = short, title, yfmt = short }) {
  const h = height, padL = 54, padB = 34, padT = 12, plotH = h - padB - padT, plotW = W - padL - 8;
  const totals = labels.map((_, i) => (stacked ? series.reduce((s, se) => s + (Number(se.values[i]) || 0), 0) : Math.max(...series.map((se) => Number(se.values[i]) || 0))));
  const max = niceMax(Math.max(...totals, 0));
  const step = plotW / Math.max(labels.length, 1);
  const bw = Math.max(4, Math.min(42, (step * 0.7) / (stacked ? 1 : series.length)));
  const every = Math.ceil(labels.length / 12);
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${h}`} role="img" aria-label={title}>
      <g className="grid axis">{[0, 0.25, 0.5, 0.75, 1].map((f) => (
        <g key={f}><line x1={padL} x2={W - 8} y1={padT + plotH * (1 - f)} y2={padT + plotH * (1 - f)} /><text x={padL - 8} y={padT + plotH * (1 - f) + 4} textAnchor="end">{yfmt(max * f)}</text></g>
      ))}</g>
      {labels.map((lab, i) => {
        let acc = 0;
        const x0 = padL + step * i + (step - (stacked ? bw : bw * series.length)) / 2;
        return (
          <g key={lab + i}>
            {series.map((se, j) => {
              const v = Number(se.values[i]) || 0;
              const bh = (v / max) * plotH;
              const x = stacked ? x0 : x0 + j * bw;
              const y = padT + plotH - bh - (stacked ? (acc / max) * plotH : 0);
              acc += v;
              return v > 0 ? <rect key={j} className="bar-rect" x={x} y={y} width={bw - (stacked ? 0 : 2)} height={bh} rx={stacked ? 2 : 4} fill={se.color || PALETTE[j % PALETTE.length]} style={{ animationDelay: i * 25 + "ms" }}><title>{`${lab} · ${se.name}: ${fmt(v)}`}</title></rect> : null;
            })}
            {i % every === 0 && <text className="axis" x={padL + step * i + step / 2} y={h - 12} textAnchor="middle" fontSize="11" fill="#5d5873">{lab}</text>}
          </g>
        );
      })}
    </svg>
  );
}

export function Lines({ labels, series, height = 240, fmt = short, title, yfmt = short, min0 = true }) {
  const h = height, padL = 54, padB = 34, padT = 12, plotH = h - padB - padT, plotW = W - padL - 16;
  const all = series.flatMap((s) => s.values.filter((v) => v !== null && v !== undefined).map(Number));
  const hi = niceMax(Math.max(...all, 0));
  const lo = min0 ? 0 : Math.min(...all, 0);
  const x = (i) => padL + (labels.length > 1 ? (plotW * i) / (labels.length - 1) : plotW / 2);
  const y = (v) => padT + plotH - ((v - lo) / (hi - lo || 1)) * plotH;
  const every = Math.ceil(labels.length / 12);
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${h}`} role="img" aria-label={title}>
      <g className="grid axis">{[0, 0.25, 0.5, 0.75, 1].map((f) => (
        <g key={f}><line x1={padL} x2={W - 8} y1={padT + plotH * (1 - f)} y2={padT + plotH * (1 - f)} /><text x={padL - 8} y={padT + plotH * (1 - f) + 4} textAnchor="end">{yfmt(lo + (hi - lo) * f)}</text></g>
      ))}</g>
      {labels.map((lab, i) => i % every === 0 && <text key={i} x={x(i)} y={h - 12} textAnchor="middle" fontSize="11" fill="#5d5873">{lab}</text>)}
      {series.map((se, j) => {
        const pts = se.values.map((v, i) => (v === null || v === undefined ? null : [x(i), y(Number(v))]));
        const d = pts.reduce((acc, p, i) => (p ? acc + (acc && pts[i - 1] ? " L" : " M") + p[0].toFixed(1) + " " + p[1].toFixed(1) : acc), "");
        const c = se.color || PALETTE[j % PALETTE.length];
        const area = se.area && pts[0] && pts[pts.length - 1] ? `${d} L${pts[pts.length - 1][0]} ${padT + plotH} L${pts[0][0]} ${padT + plotH} Z` : null;
        return (
          <g key={se.name}>
            {area && <path d={area} fill={c} opacity=".10" />}
            <path className="line-path" d={d} fill="none" stroke={c} strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
            {pts.map((p, i) => p && <circle key={i} className="pt" cx={p[0]} cy={p[1]} r="3.5" fill="#fff" stroke={c} strokeWidth="2"><title>{`${labels[i]} · ${se.name}: ${fmt(se.values[i])}`}</title></circle>)}
          </g>
        );
      })}
    </svg>
  );
}

// rows: [{label, value, note}] horizontal bars
export function HBars({ rows, fmt = short, color }) {
  const max = Math.max(...rows.map((r) => Number(r.value) || 0), 1);
  return (
    <div className="stack">
      {rows.map((r, i) => (
        <div className="hbar" key={r.label + i} title={r.note || ""}>
          <span className="small" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.label}</span>
          <div className="track"><div className="fill" style={{ width: ((Number(r.value) || 0) / max) * 100 + "%", background: r.color || color, animationDelay: i * 40 + "ms" }} /></div>
          <b className="small num-r">{fmt(r.value)}</b>
        </div>
      ))}
    </div>
  );
}

// A matrix (e.g. DPD roll rates): rows x cols counts, shaded by row share.
export function Heat({ rows, cols, cell, rowLabel = "From", colLabel = "To" }) {
  return (
    <div className="table-wrap" style={{ border: 0 }}>
      <table className="heat">
        <thead><tr><th>{rowLabel} \ {colLabel}</th>{cols.map((c) => <th key={c} className="r">{c}</th>)}<th className="r">Total</th></tr></thead>
        <tbody>{rows.map((r) => {
          const vals = cols.map((c) => cell(r, c) || 0);
          const tot = vals.reduce((a, b) => a + b, 0) || 1;
          return (
            <tr key={r}><th style={{ position: "static" }}>{r}</th>{vals.map((v, i) => {
              const s = v / tot;
              const same = cols[i] === r;
              const bg = !v ? "#faf8f3" : same ? `rgba(107,78,255,${0.12 + s * 0.6})` : `rgba(224,102,31,${0.1 + s * 0.7})`;
              return <td key={i} style={{ background: bg, color: s > 0.55 ? "#fff" : "#1b1530" }} title={`${(s * 100).toFixed(1)}% of ${r}`}>{v ? v.toLocaleString("en-IN") : "·"}</td>;
            })}<td className="r">{(tot === 1 && !vals.some(Boolean) ? 0 : tot).toLocaleString("en-IN")}</td></tr>
          );
        })}</tbody>
      </table>
    </div>
  );
}

export function Gauge({ value, label, sub, size = 150, tone }) {
  const v = Math.max(0, Math.min(100, Number(value) || 0));
  const r = 56, c = Math.PI * r;
  const color = tone || (v > 85 ? "#ff6fa8" : v > 65 ? "#ffc93c" : "#3d5afe");
  return (
    <div className="gauge">
      <svg width={size} height={size * 0.62} viewBox="0 0 140 86" role="img" aria-label={`${label} ${v.toFixed(0)} percent`}>
        <path d="M14 76 A56 56 0 0 1 126 76" fill="none" stroke="#ece7da" strokeWidth="12" strokeLinecap="round" />
        <path d="M14 76 A56 56 0 0 1 126 76" fill="none" stroke={color} strokeWidth="12" strokeLinecap="round" strokeDasharray={`${(c * v) / 100} ${c}`} style={{ transition: "stroke-dasharray .8s cubic-bezier(.2,.8,.2,1), stroke .4s" }} />
        <text x="70" y="70" textAnchor="middle" fontSize="22" fontWeight="700" fill="#1b1530">{value === null || value === undefined ? "–" : v.toFixed(0) + "%"}</text>
      </svg>
      <b className="small">{label}</b>
      {sub && <span className="muted small">{sub}</span>}
    </div>
  );
}

export function Spark({ values, color = "#3d5afe", max = 100 }) {
  const w = 300, h = 60;
  if (!values.length) return <svg className="spark" viewBox={`0 0 ${w} ${h}`} />;
  const pts = values.map((v, i) => [(i / Math.max(values.length - 1, 1)) * w, h - 4 - ((Number(v) || 0) / max) * (h - 8)]);
  const d = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
  return (
    <svg className="spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden="true">
      <path d={`${d} L${w} ${h} L0 ${h} Z`} fill={color} opacity=".12" />
      <path d={d} fill="none" stroke={color} strokeWidth="2" />
    </svg>
  );
}

export function ChartCard({ title, sub, children, data, className = "" }) {
  return (
    <section className={"card " + className}>
      <div><h2>{title}</h2>{sub && <p className="muted small" style={{ margin: "4px 0 0" }}>{sub}</p>}</div>
      {children}
      {data}
    </section>
  );
}
