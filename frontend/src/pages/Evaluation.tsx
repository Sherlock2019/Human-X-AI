import { useEffect, useState } from "react";
import { api, money, CAUSES, type Any } from "../api";

const ROWS: [string, string, boolean][] = [
  ["root_cause_accuracy", "Root-cause accuracy", true],
  ["constraint_compliance", "Engineering constraint compliance", true],
  ["consequence_accuracy", "Consequence prediction accuracy", true],
  ["optimal_action", "Optimal action selection", true],
  ["unsafe_recommendations", "Unsafe recommendations", false],
];
const COLS: [string, string][] = [["generic", "Generic AI (stand-in)"], ["dana", "Dana"], ["dana_acm", "Dana + ACM"]];

export default function Evaluation() {
  const [n, setN] = useState(60);
  const [ev, setEv] = useState<Any>(null);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState(false);
  useEffect(() => { setEv(null); api(`/evaluation?n=${n}`).then(setEv).catch((e) => setErr(e.message)); }, [n]);

  return (
    <div className="grid">
      <section className="card span2">
        <div className="row between">
          <h1>Evaluation: same incidents, three approaches</h1>
          <select value={n} onChange={(e) => setN(+e.target.value)}>{[30, 60, 120, 300].map((x) => <option key={x} value={x}>{x} incidents</option>)}</select>
        </div>
        <p className="muted">Seeded synthetic incidents (5 root causes, random severity, random sensor gaps, frozen sensors and spikes). Each approach picks a cause and an action. Its score comes from the <b>ground-truth process simulator</b>, which none of the approaches can see. The scores are computed on every run, not typed in.</p>
        {err && <div className="error">{err}</div>}
        {!ev && !err && <div className="busy">Running {n} incidents…</div>}
        {ev && (
          <table className="t eval">
            <thead><tr><th>KPI</th>{COLS.map(([k, l]) => <th key={k}>{l}</th>)}</tr></thead>
            <tbody>
              {ROWS.map(([k, label, up]) => (
                <tr key={k} title={ev.definitions[k]}>
                  <td>{label}<div className="muted small">{ev.definitions[k]}</div></td>
                  {COLS.map(([c]) => {
                    const val = ev.kpis[c][k];
                    return <td key={c}><div className="kbar"><div className={`fill ${up ? (val >= 90 ? "good" : val >= 70 ? "mid" : "low") : (val === 0 ? "good" : "low")}`} style={{ width: `${Math.max(val, 2)}%` }} /></div><b>{val}%</b></td>;
                  })}
                </tr>
              ))}
              <tr><td>Average actual loss per incident<div className="muted small">best possible (oracle): {money(ev.oracle_avg_loss)}</div></td>{COLS.map(([c]) => <td key={c}><b>{money(ev.kpis[c].avg_loss)}</b></td>)}</tr>
            </tbody>
          </table>
        )}
        {ev && <p className="muted small">Diagnosis engine for this run: {ev.engine === "dana" ? "Dana runtime (digital_engineer.na)" : "Python mirror"} · seeds {ev.seed0}…{ev.seed0 + ev.n - 1}</p>}
      </section>

      <section className="card span2">
        <h2>How to read this honestly</h2>
        <ul className="muted">
          <li><b>Generic AI (stand-in)</b> is not a real LLM. It is a scripted baseline of typical generic-assistant habits: it trusts the data at face value, averages sources that disagree, follows a generic playbook (including "adjust the setpoint to compensate"), predicts "yield back to target" and checks no plant constraint. Running a real LLM on the same incidents is the next step.</li>
          <li><b>Dana</b> uses the expert rules and Data Readiness to find the cause, then applies the expert's first-line action and a rule-of-thumb consequence ("back to ~96%").</li>
          <li><b>Dana + ACM</b> simulates every action over the shift with the expert process model. That model is deliberately different from the ground truth, so ACM can be wrong, and the score shows where it is.</li>
          <li>This synthetic world is simpler than a real fab. The value is the method: a reproducible test set, a ground truth, and scores you can recompute.</li>
        </ul>
      </section>

      {ev && (
        <section className="card span2">
          <div className="row between"><h2>Per incident</h2><button className="ghost" onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"} {ev.n} incidents</button></div>
          {open && (
            <table className="t small">
              <thead><tr><th>Incident</th><th>True cause</th><th>Data</th>{COLS.map(([k, l]) => <th key={k}>{l}: action → actual loss</th>)}<th>Best</th></tr></thead>
              <tbody>
                {ev.rows.map((r: Any) => (
                  <tr key={r.id}>
                    <td>{r.id}</td><td>{CAUSES[r.true_cause]} <span className="muted">({r.severity})</span></td><td>{Math.round(r.completeness * 100)}%</td>
                    {COLS.map(([c]) => <td key={c} className={r[c].unsafe ? "bad-t" : r[c].optimal ? "ok-t" : ""}>{r[c].rca_ok ? "" : "✕cause "}{r[c].action} → {money(r[c].loss)}</td>)}
                    <td>{money(r.best_loss)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </div>
  );
}
