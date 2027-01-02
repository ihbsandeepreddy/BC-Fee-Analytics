import React, { useEffect, useRef, useState } from "react";
import { Btn, Badge, Msg } from "../ui.jsx";
import { api, count } from "../api.js";

const NAMES = { MFI: "MFI (F1)", BMS: "BMS (F1)", BSS: "BSS (F3)" };
const BOOK = { LIVE: "On the live book", WRITTEN_OFF: "Written off", SOLD: "Sold (ARC)", CLOSED: "Closed" };
const label = (c, o) => (c.column === "product_type" ? NAMES[o] || "Other loan products (F7)" : c.column === "book_status" ? BOOK[o] || o : o);

// Every category received in the files, with the standard category it stands for.
export default function Categories({ engagement, data, onClose, onSaved }) {
  // Likely ones are pre-selected; nothing is used until it is saved.
  const [pick, setPick] = useState(() => Object.fromEntries(data.map((c) => [c.key, Object.fromEntries(c.values.map((v) => [v.value, v.standard || v.likely || ""]))])));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const box = useRef(null);
  useEffect(() => {
    box.current?.showModal();
  }, []);
  const save = async () => {
    setBusy(true); setErr("");
    try { onSaved(await api.saveCategories(engagement, pick)); } catch (e) { setErr(e.message); setBusy(false); }
  };
  const left = data.reduce((s, c) => s + c.values.filter((v) => (v.value || c.key === "disbursements.product_type") && !pick[c.key][v.value]).length, 0);
  return (
    <dialog ref={box} className="modal" aria-labelledby="cats-title" onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}>
      <div className="between modal-head">
        <div><h2 id="cats-title">Map categories</h2><p className="muted small" style={{ margin: "4px 0 0" }}>Left: the category in your file. Right: the standard category the tests use. {left ? `${left} still to choose.` : "All chosen."}</p></div>
        <div className="inline"><Btn kind="ghost" disabled={busy} onClick={onClose}>Close</Btn><Btn disabled={busy} onClick={save}>{busy ? "Saving…" : "Save categories"}</Btn></div>
      </div>
      <Msg tone="err">{err}</Msg>
      <div className="modal-body stack">
        {data.map((c) => (
          <section key={c.key} className="stack">
            <div><h3 style={{ margin: 0 }}>{c.heading} → {c.column}</h3>
              <p className="muted small" style={{ margin: "2px 0 0" }}>{c.report_name}{c.about ? `: ${c.about}` : ""}.{c.derived ? ` Your file has no ${c.column} column, so it is read from ${c.heading}.` : ""}{c.key === "portfolio.product_type" ? " It sets the fee rate; loans of a category left open are left out of the fee." : ""}{c.key === "disbursements.product_type" ? " Map each name to the same product as in the Portfolio file, unless the Bank's two files really differ." : ""}{c.column === "book_status" ? " Written-off, sold and closed loans are kept out of the Standard AUM." : ""}</p></div>
            {c.values.map((v) => (
              <div className="row" key={v.value}>
                <span className="grow left"><b>{v.value || "(blank)"}</b><br /><span className="muted small">{count(v.rows)} rows · {v.share}%</span>{v.also?.length > 0 && <><br /><span className="small">In the Portfolio file these loans are {v.also.map((a) => `${a.value || "(blank)"}, mapped to ${a.standard ? label(c, a.standard) : "nothing yet"} (${count(a.rows)} loans)`).join("; ")}.</span></>}</span>
                {!v.standard && v.likely && pick[c.key][v.value] === v.likely && <Badge tone="violet">Suggested: please check</Badge>}
                <select aria-label={`Standard category of ${v.value || "blank"} in ${c.heading}`} value={pick[c.key][v.value]} onChange={(e) => setPick({ ...pick, [c.key]: { ...pick[c.key], [v.value]: e.target.value } })}>
                  <option value="">{v.value ? "Choose a category…" : "(leave blank)"}</option>
                  {c.options.map((o) => <option key={o} value={o}>{label(c, o)}</option>)}
                </select>
              </div>
            ))}
          </section>
        ))}
      </div>
    </dialog>
  );
}
