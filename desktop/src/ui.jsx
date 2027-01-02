import React, { useEffect, useState } from "react";
import { STEPS } from "./steps.js";
import { api, count } from "./api.js";

// The headline's last word gets the highlighter stroke.
const hl = (title) => {
  if (typeof title !== "string") return title;
  const i = title.lastIndexOf(" ");
  return i < 0 ? <span className="hl">{title}</span> : <>{title.slice(0, i + 1)}<span className="hl">{title.slice(i + 1)}</span></>;
};
/** Every screen's title block: the step, the title, an optional one-line purpose under it,
 * the screen's own actions, and (with ``step`` and ``go``) the same "Next: ..." button. */
export const Header = ({ eyebrow, title, sub, step, go, children }) => {
  const i = STEPS.findIndex((s) => s.id === step);
  const next = i >= 0 && i < STEPS.length - 1 ? STEPS[i + 1] : null;
  return (
    <>
      <header className="head">
        <div>{eyebrow && <div className="eyebrow">{eyebrow}</div>}<h1>{hl(title)}</h1></div>
        <div className="head-actions">{children}{next && go && <button className="btn ghost" onClick={() => go(next.id)}>Next: {next.label}</button>}</div>
      </header>
      {sub && <p className="muted head-sub">{sub}</p>}
    </>
  );
};
export const Card = ({ children, className = "", ...p }) => <section className={"card " + className} {...p}>{children}</section>;
export const Btn = ({ kind = "primary", children, ...p }) => <button className={"btn " + kind} {...p}>{children}</button>;
export const Badge = ({ tone = "gray", children }) => <span className={"badge " + tone}>{children}</span>;
export const Field = ({ id, label, children }) => (
  <div className="field"><label htmlFor={id}>{label}</label>{children}</div>
);
export const Stat = ({ tone = "white", label, value, sub }) => (
  <div className={"stat " + tone}><div className="stat-label">{label}</div><div className="stat-value">{value}</div>{sub && <div className="stat-sub">{sub}</div>}</div>
);
export const Ring = ({ pct }) => {
  const c = 2 * Math.PI * 44;
  return (
    <svg width="104" height="104" viewBox="0 0 104 104" role="img" aria-label={pct + " percent complete"}>
      <circle cx="52" cy="52" r="44" fill="#fff" stroke="#1b1530" strokeWidth="15" /><circle cx="52" cy="52" r="44" fill="none" stroke="#ffffff" strokeWidth="10" />
      {pct > 0 && <circle cx="52" cy="52" r="44" fill="none" stroke="#22b07d" strokeWidth="10" strokeLinecap="round"
        strokeDasharray={`${(c * pct) / 100} ${c}`} transform="rotate(-90 52 52)" />}
      <text x="52" y="59" textAnchor="middle" fontFamily="Cascadia Mono, Consolas, monospace" fontWeight="700" fontSize="20" fill="#1b1530">{pct}%</text>
    </svg>
  );
};
export const Msg = ({ tone = "info", children }) => children ? <div className={"msg " + tone} role={tone === "err" ? "alert" : "status"}>{children}</div> : null;
export const NeedEngagement = ({ go }) => (
  <Card><b>No engagement open.</b><span className="muted">Create or open one on Start first.</span><div><Btn onClick={() => go("start")}>Go to Start</Btn></div></Card>
);
export const NeedRun = ({ go }) => (
  <Card><b>No test run yet.</b><span className="muted">Load data, then run the Basic Analytics and Fraud Risk Analytics tests.</span><div><Btn onClick={() => go("run")}>Go to Run tests</Btn></div></Card>
);
// The box shown while a screen's data is on its way; after a few seconds it says why.
export function Waiting({ height }) {
  const [busy, setBusy] = useState(undefined);
  useEffect(() => {
    let gone = false, timer;
    const look = () => api.state().then((s) => { if (!gone) { setBusy(s.busy || null); timer = setTimeout(look, 3000); } }).catch(() => {});
    timer = setTimeout(look, 4000);
    return () => { gone = true; clearTimeout(timer); };
  }, []);
  return <>
    {busy !== undefined && <p className="muted" style={{ margin: 0 }}>{busy ? `Still loading: the engine is busy (${busy.kind}${busy.percent != null ? `, ${busy.percent}%` : ""}). This opens by itself.` : "Still loading: the engine is reading your files. This opens by itself."}</p>}
    <div className="skeleton" style={{ height }} />
  </>;
}
export const plural = (n, one, many) => `${Number(n).toLocaleString("en-IN")} ${n === 1 ? one : many || one + "s"}`;

// Loans whose category is not mapped have no fee, and a run made before a change of
// categories is out of date: both are said wherever results are read.
export function CategoryGap({ engagement, go, version, stale, files }) {
  const [cats, setCats] = useState([]);
  useEffect(() => { setCats([]); if (engagement) api.categories(engagement).then(setCats).catch(() => {}); }, [engagement, version]);
  const open = cats.filter((c) => c.todo);
  const product = open.find((c) => c.key === "portfolio.product_type");
  if (!open.length && !stale && !files) return null;
  return <>
    {open.length > 0 && <div className="between"><Msg tone={product ? "err" : "info"}>{product ? `${count(product.todo_rows)} loans have no product, so the BC fee leaves them out. Map ${product.heading} to MFI, BMS, BSS or Other. ` : ""}Not mapped yet: {open.map((c) => `${c.heading} (${count(c.todo)})`).join(", ")}. Tests that need them do not run.</Msg><Btn onClick={() => go("mapping")}>Map categories</Btn></div>}
    {files && <div className="between"><Msg tone="err">The files in use have changed since this run (loaded, rebuilt, or left out). Run the tests again before using its results or exporting.</Msg><Btn onClick={() => go("run")}>Open Run tests</Btn></div>}
    {stale && <div className="between"><Msg tone="err">The categories have changed since this run. Run the tests again before using its results or exporting.</Msg><Btn onClick={() => go("run")}>Open Run tests</Btn></div>}
  </>;
}
