import { useEffect, useState } from "react";
import { api, money, pct, CAUSES, type Any } from "../api";
import { AcmAssessment } from "../components/AcmAssessment";
import "../acm.css";

const QUESTIONS = [
  "Why did our production yield drop?",
  "Can we trust the diagnosis when sensor data is missing?",
  "What happens if we continue production instead of stopping for maintenance?",
];

export type SimStep = { id: string; label: string; state: "done" | "now" | "todo"; detail: string };

// Tasks the digital twin was trained for: a demo case, or a random incident of one trained root cause.
const TASK_NAME = "Restore yield on ETCH-07 at the lowest loss, without breaking a constraint";

export default function Control({ onChange, onSteps }: { onChange: () => void; onSteps: (s: SimStep[]) => void }) {
  const [v, setV] = useState<Any>(null);
  const [sel, setSel] = useState<string>("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const [answer, setAnswer] = useState<Any>(null);
  const [ran, setRan] = useState(false);
  const [trainer, setTrainer] = useState<Any>(null);
  const [task, setTask] = useState("demo");
  useEffect(() => { api("/studio/questions").then((q) => setTrainer(q.expert)).catch(() => {}); return () => onSteps([]); }, []);
  useEffect(() => { if (v) setRan(!!(v.approval || v.executed)); }, [v?.incident.id]);
  useEffect(() => {
    if (!v) return;
    const s = (id: string, label: string, done: boolean, now: boolean, detail: string): SimStep => ({ id, label, state: done ? "done" : now ? "now" : "todo", detail });
    onSteps([
      s("sim-task", "Task & trained knowledge", true, false, `Task ${v.incident.id}, knowledge ${v.kb_version}`),
      s("sim-data", "Plant data & readiness", true, false, v.readiness.summary),
      s("sim-diag", "Dana diagnoses", true, false, v.diagnosis.text),
      s("sim-propose", "Dana proposes actions", true, false, `${v.acm.options.length} actions proposed`),
      s("sim-acm", "ACM simulates each action", ran, !ran, ran ? "Predictions ready" : "Press Run simulation"),
      s("sim-approve", "Human approval", !!v.approval || !!v.executed, ran && !v.approval, v.approval ? `Approved: ${v.approval.label}` : "Waiting for your decision"),
      s("sim-outcome", "Execute once & learn", !!v.executed, !!v.approval && !v.executed, v.executed ? `${v.executed.verdict}` : "After approval"),
    ]);
  }, [v, ran]);

  const load = (p: Promise<Any>, label: string) => {
    setBusy(label); setErr("");
    return p.then((d) => { setV(d); onChange(); return d; })
      .catch((e) => setErr(e.message)).finally(() => setBusy(""));
  };
  useEffect(() => { load(api("/incident"), "Dana is analysing the incident…"); }, []);
  useEffect(() => { if (v && !v.acm.options.some((o: Any) => o.action === sel)) setSel(v.acm.recommended ?? ""); }, [v]);

  if (!v) return <div className="card">{err || busy || "Loading…"}</div>;
  const inc = v.incident, rd = v.readiness, dg = v.diagnosis, acm = v.acm;
  const opt = acm.options.find((o: Any) => o.action === sel);
  const rec = acm.options.find((o: Any) => o.recommended);
  const ask = (q: string) => api("/ask", { q }).then((a) => setAnswer({ q, ...a })).catch((e) => setErr(e.message));
  const newInc = (body: Any) => { setAnswer(null); load(api("/incident", body), "Loading a new incident…"); };

  return (
    <div className="grid">
      <section className="card span2 task-bar" id="sim-task">
        <div>
          <div className="lbl">Step 1 · Task given to the Dana digital twin</div>
          <h1 style={{ marginTop: 4 }}>{TASK_NAME}</h1>
          <div className="task-meta">
            <span>{inc.fab} · {inc.line} · plasma etch {inc.tool} · case <b>{inc.id}</b></span>
            {trainer && <span>Trained by <b>{trainer.name}</b> ({trainer.role})</span>}
            <span>Knowledge version <code>{v.kb_version}</code></span>
            <span>Engine: {dg.engine === "dana" ? "Dana runtime · digital_engineer.na" : "Python mirror"}</span>
          </div>
        </div>
        <div className="row gap wrap" style={{ justifyContent: "flex-end" }}>
          {inc.anomaly ? <span className="badge bad">⚠ Anomaly detected</span> : <span className="badge ok">✓ In control</span>}
          <label className="small muted">Case to run<br />
            <select value={task} onChange={(e) => { setTask(e.target.value); e.target.value === "demo" ? newInc({ demo: true }) : newInc({ cause: e.target.value === "random" ? null : e.target.value }); }}>
              <option value="demo">Demo: Fab 01 Line 03 (calibration drift)</option>
              <option value="random">New random incident</option>
              {Object.entries(CAUSES).map(([k, l]) => <option key={k} value={k}>New incident · {l}</option>)}
            </select>
          </label>
        </div>
      </section>

      {err && <div className="card span2 error">{err}</div>}
      {busy && <div className="card span2 busy">{busy}</div>}

      <div className="span2 step-h" id="sim-data"><span className="step-n">2</span><h2>Plant data &amp; Data Readiness Agent</h2><span className="muted small">what the digital twin sees, and how far it can trust it</span></div>
      <section className="kpis span2">
        <Kpi label="Production yield" value={`${inc.yield_now}%`} sub={`Target: ${inc.target}%`} tone={inc.anomaly ? "bad" : "ok"} />
        <Kpi label="Data completeness" value={pct(rd.completeness)} sub={rd.conflicts.length ? `${rd.conflicts.length} source conflict(s)` : "Sources agree"} tone={rd.completeness < 0.95 ? "warn" : "ok"} />
        <Kpi label="Diagnosis confidence" value={pct(dg.confidence)} sub={dg.needs_validation ? "Needs independent validation" : "Consistent evidence"} tone={dg.confidence < 0.6 ? "warn" : "ok"} />
        <Kpi label="Savings of recommended action" value={rec ? money(rec.savings_vs_continue) : "—"} sub={rec ? `vs. continuing · ${rec.label}` : "No safe action"} tone="ok" />
      </section>

      <section className="card">
        <h2>Wafer defect map</h2>
        <WaferMap cells={inc.wafer_map} />
        <div className="legend"><span><i className="sq pass" />Pass</span><span><i className="sq fail" />Defect</span></div>
        <h3>Lots in this shift</h3>
        <div className="lots">
          {inc.lots.map((l: Any) => <div key={l.lot} className={l.yield < 90 ? "lot low" : "lot"}><b>{l.lot}</b><span>{l.yield}%</span></div>)}
        </div>
      </section>

      <section className="card">
        <h2>Data Readiness Agent</h2>
        <p className="muted small">{rd.summary}</p>
        <TempChart v={v} />
        <table className="t small">
          <thead><tr><th>Sensor</th><th>Source</th><th>Data</th><th>Status</th></tr></thead>
          <tbody>
            {rd.sensors.map((s: Any) => (
              <tr key={s.id} title={s.issues.join("; ")}>
                <td>{s.label}</td><td className="muted">{s.source}</td><td>{s.present}/{s.expected}</td>
                <td><span className={`chip ${s.status}`}>{s.status === "ok" ? "✓ ok" : s.status === "degraded" ? "◐ degraded" : "✕ unusable"}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
        {rd.conflicts.map((c: Any, i: number) => <div key={i} className="note warn">⇄ {c.detail}</div>)}
      </section>

      <section className="card span2" id="sim-diag">
        <div className="row between">
          <div className="step-h"><span className="step-n">3</span><h2>Dana diagnoses the root cause</h2></div>
          <span className="muted small">Engine: {dg.engine === "dana" ? "Dana runtime · digital_engineer.na" : "Python mirror of digital_engineer.na"}</span>
        </div>
        <p className="lead">{dg.text}</p>
        <div className="two">
          <div>
            <h3>Root-cause ranking</h3>
            {dg.ranked.map((r: Any) => (
              <div key={r.cause} className="bar-row">
                <span>{r.label}</span>
                <div className="bar"><div style={{ width: pct(r.p) }} className={r.cause === dg.top.cause ? "fill top" : "fill"} /></div>
                <b>{pct(r.p)}</b>
              </div>
            ))}
          </div>
          <div>
            <h3>Expert rules used</h3>
            {dg.fired.map((r: Any) => <div key={r.id} className="rule fired">✓ <b>{r.id}</b> {r.title} <span className="src">{r.source}</span></div>)}
            {dg.unknown.map((r: Any) => <div key={r.id} className="rule unknown">? <b>{r.id}</b> {r.title} <span className="muted">(missing: {r.missing.join(", ")})</span></div>)}
            {!dg.fired.length && <div className="muted">No approved rule fired.</div>}
          </div>
        </div>
      </section>

      <section className="card span2" id="sim-propose">
        <div className="step-h"><span className="step-n">4</span><h2>Dana proposes {acm.options.length} of {acm.n_library} actions from the expert library</h2></div>
        <table className="t small" style={{ marginTop: 10 }}>
          <thead><tr><th>Plan</th><th>Action</th><th>Why Dana proposed it</th><th>Downtime</th><th>Cost</th></tr></thead>
          <tbody>{acm.options.map((o: Any, i: number) => <tr key={o.action}><td><b>P{i + 1}</b></td><td>{o.label}</td><td className="muted">{o.proposed_because}</td><td>{o.downtime_min} min</td><td>{money(o.cost_usd)}</td></tr>)}</tbody>
        </table>
        <div className="flow small">
          <span>Next: <b>ACM predicts</b> the consequences of each plan over the next {v.economics.horizon_h} h shift (on a copy of the estimated chamber state, with the expert's consequence models and engineering constraints)</span>
          <span>→ <b>decision optimization</b> selects: {acm.optimization}</span>
        </div>
      </section>

      <AcmAssessment v={v} sel={sel} setSel={setSel} ran={ran} run={() => setRan(true)}
        approve={() => opt && load(api("/approve", { action: opt.action, plan_hash: opt.plan_hash }), "Recording approval…")}
        execute={() => load(api("/execute", {}), "Executing in simulation and measuring…")} />

      {v.executed ? <Outcome x={v.executed} /> : (
        <section className="card span2" id="sim-outcome">
          <div className="step-h"><span className="step-n">7</span><h2>Execute once &amp; learn</h2></div>
          <p className="muted">{v.approval ? `Approved: ${v.approval.label}. Press "Execute once & observe" in step 6 to run it in the simulated fab and compare predicted with actual.` : "Waiting for an approved plan (step 6)."}</p>
        </section>
      )}

      <section className="card span2">
        <h2>Ask the digital engineer</h2>
        <div className="row gap wrap">{QUESTIONS.map((q) => <button key={q} className="ghost" onClick={() => ask(q)}>{q}</button>)}</div>
        {answer && (
          <div className="answer">
            <div className="muted small">{answer.q} · <b>{answer.kind}</b></div>
            <ul>{answer.answer.map((a: string, i: number) => <li key={i}>{a}</li>)}</ul>
          </div>
        )}
      </section>
    </div>
  );
}

function Kpi({ label, value, sub, tone }: { label: string; value: string; sub: string; tone: string }) {
  return <div className="card kpi"><div className="muted small">{label}</div><div className={`kpi-v ${tone}`}>{value}</div><div className="muted small">{sub}</div></div>;
}

function WaferMap({ cells }: { cells: Any[] }) {
  const n = Math.max(...cells.map((c) => c.x)) + 1, s = 14, pad = 10, size = n * s + pad * 2;
  return (
    <svg viewBox={`0 0 ${size} ${size}`} className="wafer" role="img" aria-label="Wafer defect map">
      <circle cx={size / 2} cy={size / 2} r={size / 2 - 2} className="wafer-disc" />
      {cells.map((c, i) => <rect key={i} x={pad + c.x * s + 1} y={pad + c.y * s + 1} width={s - 2} height={s - 2} rx={2} className={c.defect ? "die fail" : "die pass"} />)}
    </svg>
  );
}

function TempChart({ v }: { v: Any }) {
  const a: (number | null)[] = v.incident.sensors.TC1_probe, b: (number | null)[] = v.incident.sensors.TC2_controller;
  const all = [...a, ...b].filter((x): x is number => x !== null);
  if (!all.length) return null;
  const lo = Math.min(...all) - 0.3, hi = Math.max(...all) + 0.3, W = 300, H = 70;
  const pts = (s: (number | null)[]) => s.map((y, i) => (y === null ? null : `${(i / (s.length - 1)) * W},${H - ((y - lo) / (hi - lo)) * H}`));
  const path = (s: (number | null)[]) => pts(s).map((p, i, arr) => (p === null ? "" : `${i === 0 || arr[i - 1] === null ? "M" : "L"}${p}`)).join(" ");
  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-label="Chamber temperature, last 8 h">
        <path d={path(a)} className="ln probe" /><path d={path(b)} className="ln ctrl" />
      </svg>
      <div className="legend small"><span><i className="sq probe" />Independent probe (FDC)</span><span><i className="sq ctrl" />Controller log (gaps = missing)</span><span className="muted">last 8 h, °C</span></div>
    </div>
  );
}

function Outcome({ x }: { x: Any }) {
  return (
    <section className="card span2 outcome" id="sim-outcome">
      <div className="step-h"><span className="step-n">7</span><h2>Executed once · measured result: predicted vs. actual</h2></div>
      <div className="row gap wrap">
        <span className={`badge ${x.verdict === "MATCH" ? "ok" : "bad"}`}>{x.verdict === "MATCH" ? "✓ MATCH" : "✕ MISMATCH"} (yield error {x.yield_error > 0 ? "+" : ""}{x.yield_error} pts)</span>
        <span className={`badge ${x.diagnosis_correct ? "ok" : "bad"}`}>True cause: {CAUSES[x.true_cause]} (severity {x.true_severity}) · diagnosis {x.diagnosis_correct ? "correct" : "wrong"}</span>
      </div>
      <table className="t">
        <thead><tr><th /><th>Yield</th><th>Total loss</th><th>Scrap</th><th>Downtime</th></tr></thead>
        <tbody>
          <tr><td>Predicted by ACM</td><td>{x.predicted.yield}%</td><td>{money(x.predicted.total_loss)}</td><td>{money(x.predicted.scrap_loss)}</td><td>{x.predicted.downtime_min} min</td></tr>
          <tr><td><b>Actual (simulated plant)</b></td><td><b>{x.actual.yield}%</b></td><td><b>{money(x.actual.total_loss)}</b></td><td>{money(x.actual.scrap_loss)}</td><td>{x.actual.downtime_min} min</td></tr>
        </tbody>
      </table>
      <h3>Evaluation criteria (from the expert)</h3>
      {x.criteria.map((c: Any) => <div key={c.id} className={`note ${c.result === "PASS" ? "ok" : c.result === "FAIL" ? "bad" : "warn"}`}>{c.result === "PASS" ? "✓" : c.result === "FAIL" ? "✕" : "?"} {c.id}: {c.text} (measured {String(c.measured)})</div>)}
      <p className="muted small">{x.factor === null || x.factor === undefined ? "No learning from this outcome: the action predicts no yield gain to calibrate." : `Learning: actual/predicted yield gain = ${x.factor.toFixed(2)}. The consequence model for this action is now calibrated ×${x.learned.factor} (${x.learned.n} outcome(s)), and future predictions use it.`}</p>
    </section>
  );
}
