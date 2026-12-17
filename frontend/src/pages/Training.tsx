// Train & validate: supervised learning with validation gates (one per workflow step of the job
// description), then save golden data + model settings, then RLHF-style learning from human preferences.
import { useEffect, useState } from "react";
import { api, money, type Any } from "../api";

const fmt = (v: number, unit: string) => `${v}${unit}`;

export default function Training({ onChange }: { onChange: () => void }) {
  const [s, setS] = useState<Any>(null);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [rl, setRl] = useState<Any>(null);
  const load = () => api("/training").then(setS).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  const call = (path: string, label: string) => {
    setBusy(label); setErr("");
    return api(path, {}).then((r) => { setS(r); if (r.result) setRl(r.result); onChange(); }).catch((e) => setErr(e.message)).finally(() => setBusy(""));
  };
  if (!s) return <div className="card">{err || "Loading…"}</div>;
  const last = s.last, its: Any[] = last?.iterations ?? [], fin = its[its.length - 1];
  const gatesOf = (it: Any) => it.gates as Any[];
  const maxMse = Math.max(...its.map((i) => i.train_mse), 1);
  const saved = s.saved?.settings;
  const prefs: Any[] = s.preferences ?? [];

  return (
    <div className="grid">
      <section className="card span2">
        <h1>Train &amp; validate the digital twin</h1>
        <p className="muted">Supervised learning on labelled cases, with one validation gate per workflow step of the job description ({s.job.role}). The loop runs the digital twin again and again until every gate passes; only then can the result be saved as golden data and model settings. After that, people's preferences between plans tune the decision policy (RLHF-style).</p>
        <div className="loop-flow" style={{ marginTop: 10 }}>
          <b>1 Run the twin on 40 training cases</b>→<b>2 Measure each step's KPI on 30 validation cases</b>→<b>3 Gate: all targets met?</b>→
          <span>no → <b>4 Fit ACM's process model to the labels</b> → back to 1</span>→<span>yes → <b>5 Save golden data + model settings</b></span>→<b>6 RLHF: learn from human preferences</b>
        </div>
        <p className="tiny muted" style={{ marginTop: 8 }}>Labels = the synthetic fab's hidden ground truth (true cause, actual yield of every action). Training seeds 2000–2039 and validation seeds 3000–3029 never overlap. Dana's rules run in their Python mirror here for speed (a test checks they give the same results as the Dana runtime).</p>
        <div className="row gap" style={{ marginTop: 12 }}>
          <button className="primary" disabled={!!busy} onClick={() => call("/training/run", "Training: running the digital twin and fitting ACM until the gates pass (about 20 s)…")}>▶ Start supervised training</button>
          <button className="primary" disabled={!!busy || !last?.passed} onClick={() => call("/training/save", "Saving golden data and model settings…")}>💾 Save to golden data &amp; model settings</button>
          {last && !last.passed && <span className="badge bad">Gates not all reached: save is locked</span>}
        </div>
        {busy && <div className="note warn" style={{ marginTop: 10 }}>{busy}</div>}
        {err && <div className="note bad" style={{ marginTop: 10 }}>{err}</div>}
      </section>

      {last && (
        <>
          <section className="card span2">
            <div className="row between"><h2>Validation gates per workflow step</h2>
              <span className={`gate ${last.passed ? "pass" : "fail"}`}>{last.passed ? `✓ All gates pass after ${its.length - 1} training iteration(s)` : `✕ Not reached after ${its.length - 1} iteration(s)`}</span></div>
            <table className="t">
              <thead><tr><th>Workflow step</th><th>KPI</th><th>Target</th>{its.map((i) => <th key={i.iteration}>Iter {i.iteration}{i.iteration === 0 ? " (untrained)" : ""}</th>)}</tr></thead>
              <tbody>
                {gatesOf(its[0]).map((g: Any, gi: number) => (
                  <tr key={g.metric + gi}>
                    <td><b>{g.step}</b></td><td className="muted">{g.label}</td><td>{g.better === "higher" ? "≥" : "≤"} {fmt(g.target, s.metrics[g.metric].unit)}</td>
                    {its.map((i) => { const x = gatesOf(i)[gi]; return <td key={i.iteration} className={x.pass ? "pass" : "fail"}>{x.pass ? "✓" : "✕"} {fmt(x.value, s.metrics[g.metric].unit)}</td>; })}
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="tiny muted">Measured on the 30 validation cases, which are never used for fitting. {fin?.note ?? ""}</p>
          </section>

          <section className="card">
            <h2>Training error (supervised fit)</h2>
            <p className="muted small">Mean squared error between ACM's predicted yield and the actual yield of every proposed action, on the 40 training cases.</p>
            <div className="mse-bars">{its.map((i) => <div key={i.iteration} style={{ height: `${(i.train_mse / maxMse) * 100}%` }} title={`iteration ${i.iteration}`}><span>{i.train_mse}</span></div>)}</div>
            <div className="muted tiny">iteration 0 → {its.length - 1} · {last.seconds} s · error {its[0].train_mse} → {fin.train_mse} ({Math.round((1 - fin.train_mse / its[0].train_mse) * 100)}% lower)</div>
          </section>

          <section className="card">
            <h2>What the model learned</h2>
            <p className="muted small">ACM's process model: yield lost per unit of each fault, and how fast each fault grows per hour. Expert values (iteration 0) → trained.</p>
            <table className="t small">
              <thead><tr><th>Parameter</th><th>Expert</th><th>Trained</th></tr></thead>
              <tbody>{Object.keys(fin.params).map((p) => (
                <tr key={p}><td className="mono">{p.startsWith("y_") ? `yield loss / unit · ${p.slice(2)}` : `growth / h · ${p.slice(2)}`}</td><td>{its[0].params[p]}</td><td><b>{fin.params[p]}</b></td></tr>
              ))}</tbody>
            </table>
          </section>
        </>
      )}

      <section className="card span2">
        <div className="row between"><h2>Golden data &amp; model settings</h2>{saved ? <span className="gate pass">✓ In use by the Simulation</span> : <span className="gate fail">Not saved yet</span>}</div>
        {saved ? (
          <div className="two">
            <div className="small">
              <div>Saved <b>{saved.saved_at}</b> · knowledge <code>{saved.knowledge_version}</code> · {saved.iterations} iteration(s)</div>
              <div><b>{s.saved.golden_cases}</b> golden cases (validation set with ground-truth labels and the approved answer) in <code>backend/data/golden/golden_set.json</code></div>
              <div>Model settings in <code>backend/data/model_settings.json</code>, history in <code>model_history.json</code></div>
            </div>
            <div className="small">{(saved.gates as Any[]).map((g) => <div key={g.metric}>{g.pass ? "✓" : "✕"} {g.step}: {g.value}{s.metrics[g.metric].unit} (target {g.better === "higher" ? "≥" : "≤"} {g.target})</div>)}</div>
          </div>
        ) : <p className="muted">Run the training; when every gate passes, save. The Simulation then predicts with the trained model.</p>}
        {s.saved?.history?.length > 1 && <p className="tiny muted">Versions: {s.saved.history.map((h: Any) => h.saved_at).join(" · ")}</p>}
      </section>

      <section className="card span2">
        <div className="row between"><h2>RLHF-style learning from human feedback</h2>
          <button className="primary" disabled={!!busy || !prefs.length} onClick={() => call("/rlhf/update", "Updating the decision policy from human preferences, then re-checking every gate…")}>Learn from {prefs.length} preference(s)</button></div>
        <p className="muted small">On the Simulation page, a reviewer says which plan they prefer ("P2 rather than P1, because…"). A small reward model (Bradley–Terry, two weights: risk and downtime) moves the decision policy towards those preferences. The update is kept only if every validation gate still passes. This is preference learning on two weights, not neural-network RLHF.</p>
        <div className="two">
          <div>
            <h3>Decision policy in use</h3>
            <div className="small">Score to minimise = predicted loss + <b>${s.policy.risk_weight}</b> × risk level + <b>${s.policy.downtime_weight}</b> × downtime minutes</div>
            {rl && <div className={`note ${rl.accepted ? "ok" : "bad"}`} style={{ marginTop: 8 }}>{rl.reason} Risk weight {rl.old?.risk_weight} → {rl.new?.risk_weight}, downtime weight {rl.old?.downtime_weight} → {rl.new?.downtime_weight}. Agrees with {rl.agree_after}/{rl.n_prefs} preferences (was {rl.agree_before}).</div>}
          </div>
          <div>
            <h3>Recorded preferences</h3>
            {!prefs.length && <div className="muted small">None yet. Open the Simulation, run it, and use “Do you agree with ACM?”.</div>}
            {prefs.slice(-6).reverse().map((p, i) => <div key={i} className="small">👍 <b>{p.preferred_feat.label}</b> over {p.other_feat.label} <span className="muted">({p.incident}{p.reason ? `: ${p.reason}` : ""}; loss {money(p.preferred_feat.predicted.total_loss)} vs {money(p.other_feat.predicted.total_loss)})</span></div>)}
          </div>
        </div>
      </section>
    </div>
  );
}
