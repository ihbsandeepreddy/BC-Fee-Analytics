import React, { useEffect, useMemo, useState } from "react";
import { Card, Btn, Badge, Msg, plural } from "../ui.jsx";
import { api, money, count, ist, dmy } from "../api.js";

const month = (d) => new Date(d + "T00:00:00").toLocaleDateString("en-GB", { month: "short", year: "numeric" });
const months = (f) => {
  const m = f.months.length ? f.months : [f.as_on];
  return m.length > 2 ? `${month(m[0])} to ${month(m[m.length - 1])} (${m.length})` : m.map(month).join(", ");
};

// The files a run will read: ticked as last used, changed here, and saved when the run starts.
export function useRunFiles(engagement, version) {
  const [data, setData] = useState(null);
  const [out, setOut] = useState({}); // load_id -> left out
  const [err, setErr] = useState("");
  useEffect(() => {
    let gone = false;
    if (!engagement) { setData(null); return undefined; }
    api.files(engagement).then((d) => {
      if (gone) return;
      setData(d); setErr("");
      setOut(Object.fromEntries(d.files.map((f) => [f.load_id, !f.included])));
    }).catch((e) => { if (!gone) setErr(e.message); });
    return () => { gone = true; };
  }, [engagement, version]);
  return useMemo(() => {
    const files = data?.files || [];
    const chosen = files.filter((f) => f.ready && !out[f.load_id]).map((f) => f.load_id);
    const clashes = (data?.clashes || []).filter((c) => c.load_ids.filter((i) => chosen.includes(i)).length > 1);
    const why = !data ? "Reading the list of files" : clashes.length ? "Two of the chosen files hold the same data: leave one out" : !chosen.length ? "Choose at least one file" : "";
    return { files, chosen, clashes, why, err, ok: !why, set: (id, on) => setOut((o) => ({ ...o, [id]: !on })) };
  }, [data, out, err]);
}

export default function RunFiles({ pick, running, lastRun, go }) {
  const { files, chosen, clashes, err } = pick;
  if (!files.length) return err ? <Msg tone="err">{err}</Msg> : null;
  const used = Object.fromEntries((lastRun?.loads || []).map((x) => [x.load_id, x]));
  const change = (f) => {
    if (!lastRun?.loads) return null;
    if (!used[f.load_id]) return ["violet", "Not in the last run"];
    if (used[f.load_id].silver_version && used[f.load_id].silver_version !== f.version) return ["violet", "Rebuilt since the last run"];
    return ["gray", "Same as the last run"];
  };
  const name = (id) => files.find((f) => f.load_id === id)?.file;
  const bad = new Set(clashes.flatMap((c) => c.load_ids));
  return (
    <Card>
      <div className="between"><h2>Files for this run</h2><span className="muted">{plural(chosen.length, "file")} of {count(files.length)} chosen</span></div>
      <p className="muted small" style={{ margin: 0 }}>Check these before you run. Untick a file to leave it out: it stays loaded, and the tests, charts and exports then use only the ticked ones. Only the latest version of each file is ever used.</p>
      {clashes.map((c, i) => (
        <Msg key={i} tone="err">{c.load_ids.map(name).join(" and ")} {c.month ? `both cover ${month(c.month)}` : "are the same file under two dates"}. Their rows would count twice. Untick one.</Msg>
      ))}
      <div className="table-wrap"><table>
        <thead><tr><th style={{ width: 36 }}>Use</th><th>Report</th><th>Month</th><th>File</th><th className="r">Rows</th><th className="r">POS</th><th>Loaded</th><th>Since the last run</th></tr></thead>
        <tbody>{files.map((f) => {
          const c = f.ready && change(f);
          return (
            <tr key={f.load_id}>
              <td><input type="checkbox" aria-label={`Use ${f.file}`} disabled={running || !f.ready} checked={chosen.includes(f.load_id)} onChange={(ev) => pick.set(f.load_id, ev.target.checked)} /></td>
              <td>{f.name}</td><td>{months(f)}<br /><span className="muted small">As on {dmy(f.as_on)}</span></td>
              <td>{f.file}{bad.has(f.load_id) && <> <Badge tone="orange">Same data twice</Badge></>}{f.ready && !f.columns_checked && <><br /><button className="link small" onClick={() => go("mapping")}>Columns not confirmed yet: check them</button></>}</td>
              <td className="r">{count(f.rows)}</td><td className="r">{f.amount == null ? "" : money(f.amount)}</td>
              <td>{ist(f.loaded_at)}{f.version > 1 && <><br /><span className="muted small">Version {f.version}, rebuilt</span></>}</td>
              <td>{!f.ready ? <Btn kind="ghost" onClick={() => go("mapping")}>Needs mapping</Btn> : c && <Badge tone={c[0]}>{c[1]}</Badge>}</td>
            </tr>
          );
        })}</tbody>
      </table></div>
    </Card>
  );
}
