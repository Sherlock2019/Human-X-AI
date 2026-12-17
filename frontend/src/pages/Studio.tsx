import { useEffect, useState } from "react";
import { api, money, CAUSES, type Any } from "../api";

const KIND_LABEL: Record<string, string> = {
  rules: "Diagnostic rule", causal: "Causal relationship", actions: "Action", constraints: "Safety constraint",
  consequences: "Consequence model", criteria: "Evaluation criterion",
};

function describe(kind: string, it: Any): string {
  switch (kind) {
    case "rules": return `IF ${it.when.map((c: Any) => `${c.feature} ${c.op} ${c.value}`).join(" AND ")} THEN ${CAUSES[it.cause] ?? it.cause} (+${it.weight})`;
    case "causal": return `${it.from} —${it.rel}→ ${it.to}`;
    case "actions": return `${it.label}: ${it.downtime_min} min downtime, $${it.cost_usd}`;
    case "constraints":
      if (it.type === "max_feature") return `BLOCK "${it.action}" WHEN ${it.feature} ${it.op} ${it.value}`;
      if (it.type === "forbid_action") return `FORBID "${it.action}"`;
      if (it.type === "min_yield") return `BLOCK any action WHEN predicted yield < ${it.value}%`;
      if (it.type === "requires_cause") return `BLOCK "${it.action}" UNLESS P(${it.cause}) >= ${it.value}`;
      return `Advisory: ${it.text}`;
    case "consequences": return `${it.action}: ${Object.entries(it.effects).map(([k, m]) => `${k} × ${m}`).join(", ") || "no change"}`;
    case "criteria": return `${it.metric} ${it.op} ${it.value}`;
  }
  return JSON.stringify(it);
}

export default function Studio({ onChange }: { onChange: () => void }) {
  const [qs, setQs] = useState<Any>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [kb, setKb] = useState<Any>(null);
  const [unparsed, setUnparsed] = useState<Any[]>([]);
  const [err, setErr] = useState("");

  const loadKb = () => api("/knowledge").then(setKb).then(onChange).catch((e) => setErr(e.message));
  useEffect(() => { api("/studio/questions").then(setQs); loadKb(); }, []);
  if (!qs || !kb) return <div className="card">Loading…</div>;

  const extract = () => api("/studio/extract", { answers }).then((r) => { setUnparsed(r.unparsed); loadKb(); }).catch((e) => setErr(e.message));
  const decide = (kind: string, id: string, decision: string) => api("/studio/decide", { kind, id, decision }).then(loadKb).catch((e) => setErr(e.message));
  const reset = () => confirm("Restore the seed knowledge? Interview items and learned calibrations are removed.") && api("/knowledge/reset", {}).then(loadKb);
  const k = kb.kb;
  const lists: [string, Any[]][] = [["rules", k.rules], ["constraints", k.constraints], ["actions", k.actions], ["consequences", k.consequences], ["criteria", k.criteria]];

  return (
    <div className="grid">
      <section className="card span2">
        <h1>Create your digital twin expert</h1>
        <p className="muted">A senior engineer is about to retire after {qs.expert.years} years. First describe the job the digital twin will do, like a job description: role, tasks, workflow, results, tools, what success and failure look like, and the KPI that measures each step. Then the interview turns the expert's experience into structured knowledge. <b>Nothing reaches Dana or ACM until the expert approves it.</b> The KPIs become the validation gates of <b>Train &amp; validate</b>.</p>
        <div className="expert"><span className="avatar">{qs.expert.name[0]}</span><div><b>{qs.expert.name}</b><div className="muted small">{qs.expert.role} · {qs.expert.years} years</div></div></div>
      </section>
      {err && <div className="card span2 error">{err}</div>}

      <JobDescription />

      <section className="card">
        <div className="row between"><h2>1 · Interview</h2><button className="ghost" onClick={() => setAnswers(qs.sample)}>Fill with a sample interview</button></div>
        {qs.questions.map((q: Any) => (
          <div key={q.id} className="q">
            <label><b>{q.q}</b> <span className="muted small">→ {KIND_LABEL[q.makes]}</span></label>
            <textarea rows={2} value={answers[q.id] ?? ""} onChange={(e) => setAnswers({ ...answers, [q.id]: e.target.value })} />
          </div>
        ))}
        <button className="primary" onClick={extract} disabled={!Object.values(answers).some(Boolean)}>2 · Extract structured knowledge</button>
        <p className="muted small">Extraction is a deterministic pattern parser (no LLM): a sentence it cannot structure is shown back to you instead of being guessed.</p>
        {unparsed.map((u, i) => <div key={i} className="note warn">Could not structure ({u.question}): “{u.text}”. Please rephrase it.</div>)}
      </section>

      <section className="card">
        <h2>3 · Validate: expert review</h2>
        {!kb.drafts.length && <p className="muted">No drafts waiting. Fill in the interview and extract.</p>}
        {kb.drafts.map((d: Any) => (
          <div key={d.kind + d.item.id} className="draft">
            <div className="muted small">{KIND_LABEL[d.kind]} · draft · from interview</div>
            <div className="mono">{describe(d.kind, d.item)}</div>
            {(d.item.title || d.item.text || d.item.note) && <div className="muted small">“{d.item.title || d.item.text || d.item.note}”</div>}
            <div className="row gap"><button className="ok-btn" onClick={() => decide(d.kind, d.item.id, "approve")}>✓ Approve</button><button className="ghost" onClick={() => decide(d.kind, d.item.id, "reject")}>✕ Reject</button></div>
          </div>
        ))}
      </section>

      <section className="card span2">
        <div className="row between"><h2>4 · Knowledge available to Dana and ACM</h2><button className="ghost" onClick={reset}>Reset to seed knowledge</button></div>
        <div className="kb-grid">
          {lists.map(([kind, items]) => (
            <div key={kind}>
              <h3>{kind === "criteria" ? "Evaluation criteria" : `${KIND_LABEL[kind]}s`} ({items.filter((x) => (x.status ?? "approved") === "approved").length})</h3>
              {items.filter((x) => (x.status ?? "approved") === "approved").map((x) => (
                <div key={kind + (x.id ?? x.action)} className="kb-item"><span className="mono small">{describe(kind, x)}</span>{x.source === "interview" && <span className="badge ok">interview</span>}</div>
              ))}
            </div>
          ))}
          <div>
            <h3>Learned from outcomes</h3>
            {Object.keys(k.learned ?? {}).length === 0 && <div className="muted small">Nothing yet: approve and execute an action in the Simulation.</div>}
            {Object.entries(k.learned ?? {}).map(([a, r]: [string, Any]) => <div key={a} className="kb-item mono small">{a}: gain ×{r.factor} ({r.n} outcome(s))</div>)}
          </div>
        </div>
      </section>
    </div>
  );
}

// Job description of the digital twin expert: role, tasks, workflow (each step → KPI + target), results,
// tools, success, failure. Saved on the server; the KPIs are the validation gates of the training loop.
const LISTS: [string, string][] = [["tasks", "Tasks"], ["results", "Results (deliverables)"], ["tools", "Tools"],
  ["success", "What success looks like"], ["failure", "What failure looks like"]];
function JobDescription() {
  const [job, setJob] = useState<Any>(null);
  const [metrics, setMetrics] = useState<Any>({});
  const [msg, setMsg] = useState("");
  useEffect(() => { api("/twin/job").then((r) => { setJob(r.job); setMetrics(r.metrics); }); }, []);
  if (!job) return null;
  const set = (k: string, v: Any) => { setJob({ ...job, [k]: v }); setMsg(""); };
  const setStep = (i: number, k: string, v: Any) => set("workflow", job.workflow.map((s: Any, j: number) => (j === i ? { ...s, [k]: v } : s)));
  const save = () => api("/twin/job", job).then(() => setMsg("✓ Saved. Train & validate now uses these KPIs as gates.")).catch((e) => setMsg(e.message));
  return (
    <section className="card span2 jd">
      <div className="row between"><h2>A · Job description of the digital twin</h2><div className="row gap"><span className="muted small">{msg}</span><button className="primary" onClick={save}>Save job description</button></div></div>
      <div className="jd-grid">
        <label>Role<input value={job.role} onChange={(e) => set("role", e.target.value)} /></label>
        <label>Mission<input value={job.mission ?? ""} onChange={(e) => set("mission", e.target.value)} /></label>
      </div>
      <h3>Workflow · KPI to measure at each step (validation gate)</h3>
      <table className="t small">
        <thead><tr><th>#</th><th>Step</th><th>KPI</th><th>Target</th><th>How it is measured</th></tr></thead>
        <tbody>
          {job.workflow.map((s: Any, i: number) => {
            const m = metrics[s.kpi];
            return (
              <tr key={i}>
                <td><span className="step-n" style={{ width: 22, height: 22, fontSize: 11 }}>{i + 1}</span></td>
                <td><input value={s.name} onChange={(e) => setStep(i, "name", e.target.value)} /></td>
                <td><select value={s.kpi} onChange={(e) => setStep(i, "kpi", e.target.value)}>
                  <option value="">(no gate)</option>
                  {Object.entries(metrics).map(([k, mm]: Any) => <option key={k} value={k}>{mm.label}</option>)}
                </select></td>
                <td>{s.kpi ? <span className="row gap">{m?.better === "higher" ? "≥" : "≤"}<input type="number" step="0.5" value={s.target} onChange={(e) => setStep(i, "target", Number(e.target.value))} style={{ width: 80 }} />{m?.unit}</span> : <span className="muted">—</span>}</td>
                <td className="muted">{m?.how ?? "not measured yet"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="jd-lists">
        {LISTS.map(([k, label]) => (
          <label key={k}>{label}<textarea rows={4} value={(job[k] ?? []).join("\n")} onChange={(e) => set(k, e.target.value.split("\n"))} /><span className="tiny muted">one per line</span></label>
        ))}
      </div>
    </section>
  );
}

// Human Incentives: the expert who trains a digital engineer earns 70 % of the current salary of the
// equivalent human role, once that digital engineer reaches full operation. Salary is a placeholder.
const SHARE = 0.7;
export function Incentives({ expert, k }: { expert: Any; k: Any }) {
  const [salary, setSalary] = useState<number>(() => Number(localStorage.getItem("hx_salary")) || 150000);
  useEffect(() => { localStorage.setItem("hx_salary", String(salary)); }, [salary]);
  const ok = (xs: Any[]) => xs.filter((x) => (x.status ?? "approved") === "approved").length;
  const outcomes = Object.values(k.learned ?? {}).reduce((s: number, r: Any) => s + (r.n ?? 0), 0);
  const milestones: [string, boolean, string][] = [
    ["Diagnosis rules approved", ok(k.rules) > 0, `${ok(k.rules)} rule(s)`],
    ["Engineering constraints approved", ok(k.constraints) > 0, `${ok(k.constraints)} constraint(s)`],
    ["Consequence models approved", ok(k.consequences) > 0, `${ok(k.consequences)} model(s)`],
    ["Evaluation criteria approved", ok(k.criteria) > 0, `${ok(k.criteria)} criterion(s)`],
    ["Validated on a real outcome (predicted vs actual)", outcomes > 0, outcomes ? `${outcomes} outcome(s)` : "approve and execute an action in the Simulation"],
  ];
  const done = milestones.filter((m) => m[1]).length, full = done === milestones.length;
  const yearly = salary * SHARE;
  return (
    <section className="card span2">
      <div className="row between"><h2>Human Incentives</h2><span className={`badge ${full ? "ok" : "warn"}`}>{full ? "✓ Full operation: incentive active" : `In training: ${done}/${milestones.length} milestones`}</span></div>
      <p className="muted">The expert who creates and trains a digital engineer is paid for it: <b>{SHARE * 100}% of the current salary of the equivalent human role</b>, for the digital engineer they trained, once it reaches full operation. Knowledge transfer becomes an income, not a loss.</p>
      <div className="two">
        <div>
          <div className="expert"><span className="avatar">{expert.name[0]}</span><div><b>{expert.name}</b> · trainer<div className="muted small">Digital engineer: ETCH-07 · equivalent role: {expert.role}</div></div></div>
          <label className="small muted" style={{ display: "block", marginTop: 12 }}>Current salary of the equivalent role (USD / year, placeholder)
            <input type="number" min={0} step={1000} value={salary} onChange={(e) => setSalary(Math.max(0, Number(e.target.value)))} style={{ display: "block", marginTop: 4 }} />
          </label>
          <div className="sim-grid" style={{ marginTop: 12 }}>
            <div><div className="muted small">Incentive ({SHARE * 100}%)</div><div className={`big ${full ? "ok" : ""}`}>{money(yearly)}<small> / year</small></div></div>
            <div><div className="muted small">Per month</div><div className="big">{money(yearly / 12)}</div></div>
          </div>
          <p className="muted small">{full ? "Payable now: the digital engineer is in full operation." : "Accrues once every milestone is reached."} Draft model: amounts, payout period and the definition of “full operation” are placeholders to agree with each company.</p>
        </div>
        <div>
          <h3>Training to full operation</h3>
          {milestones.map(([label, isDone, detail]) => <div key={label} className={`note ${isDone ? "ok" : "warn"}`}>{isDone ? "✓" : "○"} {label} <span className="muted small">({detail})</span></div>)}
        </div>
      </div>
    </section>
  );
}
