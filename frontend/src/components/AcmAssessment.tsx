// The ACM section of the Control Center, laid out like ACM-V2's "Consequence Assessment" page
// (frontend/src/pages/Assessment.tsx): goal & pre-check, ACM recommendation, predicted change across
// connected objects (RelationshipGraph), live 2D view, side-by-side comparison (R31), plan cards, human review.
import { useEffect, useState } from "react";
import { api, money, pct, type Any } from "../api";
import { AcmStage, OBJECTS, RELS, buildTimeline, type StagePhase } from "./AcmStage";

// ---- RelationshipGraph, ported from ACM-V2 components/RelationshipGraph.tsx ----------------------
const GW = 180, GH = 50;
const LAYOUT: Record<string, [number, number]> = {
  temp_controller: [110, 50], rf_generator: [300, 50], mfc: [490, 50], chamber_wall: [680, 50], wafer_lot: [860, 50],
  chamber: [395, 190], safety: [760, 190], yield: [180, 330], uptime: [470, 330], loss: [760, 330],
};
const REL_LABEL: Record<string, string> = { chamber: "part of", yield: "drives", uptime: "drives", loss: "costs", safety: "checked by" };

function clip([cx, cy]: [number, number], [px, py]: [number, number]): [number, number] {
  const dx = px - cx, dy = py - cy;
  if (!dx && !dy) return [cx, cy];
  const s = Math.min(Math.abs((GW / 2 + 4) / (dx || 1e-9)), Math.abs((GH / 2 + 4) / (dy || 1e-9)));
  return [cx + dx * s, cy + dy * s];
}

function RelationshipGraph({ deltas, effectOf }: { deltas: Record<string, string>; effectOf: Record<string, string> }) {
  const height = 330 + GH / 2 + 40;
  return (
    <figure className="graph" style={{ margin: 0 }}>
      <svg viewBox={`0 0 960 ${height}`} role="img" aria-label="Chamber objects and the predicted change on each. The same information is in the list below.">
        <defs>
          <marker id="acm-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="rgba(255,255,255,.45)" /></marker>
          <marker id="acm-arr-hi" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="var(--accent)" /></marker>
        </defs>
        {RELS.map(([s, t, dashed]) => {
          const [x1, y1] = clip(LAYOUT[s], LAYOUT[t]), [x2, y2] = clip(LAYOUT[t], LAYOUT[s]);
          const hi = deltas[s] && deltas[t];
          return (
            <g key={s + t}>
              <line x1={x1} y1={y1} x2={x2} y2={y2} className={`edge ${dashed ? "unknown" : ""} ${hi ? "hi" : ""}`} markerEnd={`url(#${hi ? "acm-arr-hi" : "acm-arr"})`} />
              <text x={x1 + (x2 - x1) * 0.5 + 6} y={y1 + (y2 - y1) * 0.5 - 4} textAnchor="middle" className="elabel">{REL_LABEL[t] ?? "affects"}</text>
            </g>
          );
        })}
        {OBJECTS.map((o) => {
          const [x, y] = LAYOUT[o.id];
          const d = deltas[o.id], e = effectOf[o.id];
          const col = e === "warning" ? "var(--review)" : e === "blocked" ? "var(--fail)" : e === "benefit" ? "var(--pass)" : e === "unknown" ? "var(--unknown)" : "var(--accent)";
          return (
            <g key={o.id} className="node" transform={`translate(${x - GW / 2},${y - GH / 2})`} aria-label={`${o.name}${d ? `, predicted ${d}` : ""}`}>
              <rect width={GW} height={GH} rx={10} strokeDasharray={o.id === "safety" ? "5 4" : undefined} style={d ? { stroke: col, strokeWidth: 2.2 } : undefined} />
              <text x={12} y={21} style={{ fontWeight: 600 }}>{o.name}</text>
              <text x={12} y={38} className="elabel" style={{ fontSize: 10 }}>{o.key ? `component · ${o.unit}` : o.id === "safety" ? "engineering constraints" : o.id === "chamber" ? "equipment" : "KPI"}</text>
              {d && <text x={GW / 2} y={GH + 18} textAnchor="middle" className="delta-label" style={{ fill: col }}>{e === "warning" ? "⚠ " : e === "blocked" ? "⛔ " : ""}{d}</text>}
            </g>
          );
        })}
      </svg>
      <figcaption className="faint tiny mt-s">Arrows point from source to target. Dashed means a check, not a physical link. Highlighted objects change in the prediction (green = benefit, amber = warning, red = blocked).</figcaption>
    </figure>
  );
}

// ---- human feedback for RLHF-style learning ---------------------------------------------------------
function FeedbackBox({ options, rec, pid }: { options: Any[]; rec: Any; pid: (a: string) => string }) {
  const alts = options.filter((o) => o.predicted && o.status !== "BLOCKED" && o.action !== rec.action);
  const [pick, setPick] = useState(alts[0]?.action ?? "");
  const [reason, setReason] = useState("");
  const [msg, setMsg] = useState("");
  useEffect(() => { setMsg(""); setPick(alts[0]?.action ?? ""); }, [rec.action, options.length]);
  if (!alts.length) return null;
  const send = (preferred: string, other: string) => api("/feedback", { preferred, other, reason })
    .then((r) => setMsg(`✓ Recorded (${r.n} preference(s)). Train & validate → "Learn from preferences" updates the policy.`)).catch((e) => setMsg(e.message));
  const next = [...alts].sort((a, b) => a.predicted.total_loss - b.predicted.total_loss)[0];
  return (
    <section className="glass panel rise" aria-label="Human feedback">
      <div className="panel-head"><h2 className="hud-label">Do you agree with ACM? · human feedback (RLHF)</h2><span className="tiny faint">used to tune the decision policy, never to skip a constraint</span></div>
      <div className="row">
        <button className="btn" onClick={() => send(rec.action, next.action)}>👍 Agree: {pid(rec.action)} over {pid(next.action)}</button>
        <span className="small dim">or I prefer</span>
        <select value={pick} onChange={(e) => setPick(e.target.value)} className="chip" style={{ padding: "6px 10px" }}>
          {alts.map((o) => <option key={o.action} value={o.action}>{pid(o.action)} · {o.label}</option>)}
        </select>
        <span className="small dim">over {pid(rec.action)} because</span>
        <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. less risk on this line" style={{ flex: 1, minWidth: 180, padding: "8px 10px", border: "1px solid var(--glass-border-hi)", borderRadius: 8 }} />
        <button className="btn-primary" onClick={() => send(pick, rec.action)}>Send preference</button>
      </div>
      {msg && <p className="small mt-s accent">{msg}</p>}
    </section>
  );
}

// ---- small pieces in the ACM style ----------------------------------------------------------------
function Badge({ s, children }: { s: "pass" | "fail" | "review" | "unknown"; children: React.ReactNode }) {
  const ico = { pass: "✓", fail: "✕", review: "!", unknown: "?" }[s];
  return <span className={`badge st-${s}`}><span className="ico">{ico}</span>{children}</span>;
}
const statusOf = (o: Any) => (o.status === "BLOCKED" ? <Badge s="fail">Blocked</Badge> : o.status === "NO MODEL" ? <Badge s="unknown">No model</Badge> : o.checks?.length ? <Badge s="review">Review</Badge> : <Badge s="pass">Pass</Badge>);

export function AcmAssessment({ v, sel, setSel, ran, run, approve, execute }: { v: Any; sel: string; setSel: (a: string) => void; ran: boolean; run: () => void; approve: () => void; execute: () => void }) {
  const { acm, diagnosis: dg, readiness: rd, incident: inc } = v;
  const options: Any[] = acm.options;
  const pid = (a: string) => `P${options.findIndex((o) => o.action === a) + 1}`;
  const cont = options.find((o) => o.action === "continue");
  const rec = options.find((o) => o.recommended);
  const opt = options.find((o) => o.action === sel) ?? rec ?? options[0];
  const phase: StagePhase = v.executed ? "executed" : v.approval ? "approved" : ran ? "predicted" : "idle";
  const tl = buildTimeline(opt, cont, acm.state_estimate);
  const notChosen = options.filter((o) => !o.recommended).map((o) =>
    `${pid(o.action)} (${o.label}): ${o.status === "BLOCKED" ? `blocked by ${o.checks.filter((c: Any) => c.result === "BLOCKED").map((c: Any) => c.id).join(", ")}` : !o.predicted ? "no consequence model" : `${money(o.predicted.total_loss - (rec?.predicted.total_loss ?? 0))} more loss`}`);
  const missing = [
    ...dg.unknown.map((u: Any) => `Rule ${u.id} could not be checked: missing ${u.missing.join(", ")}.`),
    ...rd.sensors.filter((s: Any) => s.status !== "ok").map((s: Any) => `${s.label}: ${s.issues.join("; ")}.`),
    ...Object.entries(acm.state_estimate).filter(([, e]: Any) => !String(e.basis).startsWith("measured")).map(([k, e]: Any) => `${k} not measured: ${e.basis}.`),
    "The true chamber state is hidden: predictions use the expert consequence models, not the plant itself.",
  ];
  const statusBadge = v.executed ? <Badge s="pass">Executed · observed</Badge> : v.approval ? <Badge s="pass">Approved</Badge> : ran ? <Badge s="review">Awaiting review</Badge> : <Badge s="review">Ready to run</Badge>;

  return (
    <section className="acm-ui" aria-label="ACM consequence assessment" id="sim-acm">
      <div className="page-head">
        <div>
          <p className="hud-label accent"><span className="acm-step">5</span> ACM simulates each action · What could happen? · {inc.fab} · {inc.line} · {inc.tool}</p>
          <h1 className="mt-s">Consequence Assessment</h1>
          <p className="lede">Each action Dana proposed is simulated on a copy of the estimated chamber state. Predictions are labelled measured, inferred or unknown; nothing real has changed.</p>
        </div>
        {statusBadge}
      </div>

      <section className="glass panel">
        <div className="row between"><p className="hud-label accent">Task goal interpretation &amp; pre-check</p><span className="tiny faint mono">{inc.id} · knowledge {v.kb_version}</span></div>
        <p className="mt-s strong">“Bring {inc.line} back to the {inc.target}% yield target at the lowest loss over the next {v.economics.horizon_h} h shift, without breaking an engineering constraint.”</p>
        <p className="tiny faint mt-s">Task role: ETCH-07 digital engineer (Dana proposes · ACM predicts · decision optimization selects · a human approves). Root cause: {dg.top.label} ({pct(dg.top.p)}).</p>
        <div className="grid g4 mt">
          <div><p className="hud-label">Success criteria (from the expert)</p><ul className="bullets mt-s">{v.criteria.map((c: string) => <li key={c}>{c}</li>)}<li>No engineering constraint broken (SC rules).</li></ul></div>
          <div><p className="hud-label">Intended benefits</p><ul className="bullets mt-s">
            {rec ? <><li>Yield {cont.predicted.yield}% → {rec.predicted.yield}% over the shift.</li><li>{money(rec.savings_vs_continue)} less loss than continuing.</li></> : <li>No safe action found.</li>}</ul></div>
          <div><p className="hud-label">Possible negative effects</p><ul className="bullets mt-s">
            {rec && rec.downtime_min > 0 && <li>Line stops {rec.downtime_min} min ({money(rec.predicted.downtime_loss)} of lost production).</li>}
            {rec && <li>Yield could land anywhere in {rec.yield_range[0]}–{rec.yield_range[1]}% (diagnosis confidence {pct(dg.confidence)}).</li>}
            {options.filter((o) => o.status === "BLOCKED").map((o) => <li key={o.action}>{o.label} would break {o.checks.filter((c: Any) => c.result === "BLOCKED").map((c: Any) => c.id).join(", ")}.</li>)}</ul></div>
          <div><p className="hud-label">Missing information</p><ul className="bullets mt-s">{missing.map((m) => <li key={m}>{m}</li>)}</ul></div>
        </div>
      </section>

      {!ran ? (
        <section className="glass panel run-bar">
          <p className="small">Dana's diagnosis and its {options.length} proposed actions are ready. Run the simulation to compute ACM's predictions, then review.</p>
          <button className="btn-run" onClick={run}>▷ Run simulation</button>
        </section>
      ) : (
        <>
          <section className="glass panel rise" aria-label="Output of each simulation">
            <div className="panel-head"><h2 className="hud-label">Output of each simulation · next {v.economics.horizon_h} h shift</h2><span className="tiny faint">click a plan to inspect it below</span></div>
            <div className="sim-outs">
              {options.map((o) => {
                const st = o.recommended ? "rec" : o.status === "BLOCKED" ? "blocked" : !o.predicted ? "unknown" : "ok";
                return (
                  <button key={o.action} className={`sim-out ${st} ${o.action === opt.action ? "on" : ""}`} onClick={() => setSel(o.action)}>
                    <div className="row between"><b>{pid(o.action)}</b>{o.recommended ? <span className="ribbon">✓ Best</span> : o.status === "BLOCKED" ? <Badge s="fail">Blocked</Badge> : !o.predicted ? <Badge s="unknown">No model</Badge> : <Badge s="pass">Allowed</Badge>}</div>
                    <div className="small strong mt-s">{o.label}</div>
                    <div className="sim-y">{o.predicted ? `${o.predicted.yield}%` : "?"}<small> yield</small></div>
                    <div className="tiny dim">{o.predicted ? `range ${o.yield_range[0]}–${o.yield_range[1]}%` : "cannot be predicted"}</div>
                    <div className="sim-kv"><span>Loss</span><b>{o.predicted ? money(o.predicted.total_loss) : "—"}</b></div>
                    <div className="sim-kv"><span>vs continue</span><b className={(o.savings_vs_continue ?? 0) > 0 ? "pos" : ""}>{o.predicted ? money(o.savings_vs_continue) : "—"}</b></div>
                    <div className="sim-kv"><span>Downtime</span><b>{o.downtime_min} min</b></div>
                    <div className="sim-kv"><span>Risk</span><b>{o.risk}</b></div>
                    {o.status === "BLOCKED" && <div className="tiny" style={{ color: "var(--fail)" }}>⛔ {o.checks.filter((c: Any) => c.result === "BLOCKED").map((c: Any) => c.id).join(", ")}</div>}
                  </button>
                );
              })}
            </div>
          </section>

          <section className="glass panel brackets rise" aria-label="ACM recommendation">
            <p className="hud-label accent">ACM recommendation</p>
            <p className="mt-s" style={{ fontSize: 16 }}>
              {rec ? <strong>Recommend {pid(rec.action)}. </strong> : <strong>No plan recommended. </strong>}
              {acm.why} {notChosen.length > 0 && <>Not chosen: {notChosen.join("; ")}. </>}
              This follows from the expert consequence models and the measured data only. It is not a guarantee about the real chamber, and it still needs your approval.
            </p>
          </section>

          {rec && <FeedbackBox options={options} rec={rec} pid={pid} />}

          <div className="grid g2 rise">
            <section className="glass panel">
              <div className="panel-head">
                <h2 className="hud-label">Predicted change across connected objects</h2>
                <div className="row" style={{ gap: 6, flexWrap: "nowrap", flexShrink: 0 }} role="group" aria-label="Show plan">
                  {options.map((o) => <button key={o.action} className="btn" aria-pressed={o.action === opt.action} title={o.label} onClick={() => setSel(o.action)}>{pid(o.action)}</button>)}
                </div>
              </div>
              <RelationshipGraph deltas={tl.deltas} effectOf={tl.effectOf} />
              <ol className="bullets mt" aria-label={`Predicted changes for ${pid(opt.action)}, as a list`}>
                {Object.entries(tl.deltas).map(([id, d]) => {
                  const e = tl.effectOf[id];
                  return <li key={id}>{e === "benefit" ? "✓ " : e === "warning" ? "⚠ " : e === "blocked" ? "⛔ " : ""}<strong>{OBJECTS.find((o) => o.id === id)!.name}</strong> ({OBJECTS.find((o) => o.id === id)!.key ? "direct" : "connected"}, {id === "safety" ? "rule check" : "predicted"}): {d}</li>;
                })}
                {!opt.predicted && <li>? <strong>Die yield</strong> (unknown): no approved consequence model for this action.</li>}
              </ol>
            </section>
            <AcmStage options={options} selected={opt.action} onSelect={setSel} est={acm.state_estimate} phase={phase} executed={v.executed} />
          </div>

          <section className="glass panel rise">
            <div className="panel-head"><h2 className="hud-label">Side-by-side comparison (R31)</h2></div>
            <div className="table-wrap">
              <table className="tbl">
                <thead><tr><th>Plan · consequence</th>{options.map((o) => <th key={o.action}>{pid(o.action)} · {o.label}{o.recommended && <span className="ribbon" style={{ marginLeft: 8 }}>Recommended</span>}</th>)}</tr></thead>
                <tbody>
                  <tr><td className="strong">Why Dana proposed it</td>{options.map((o) => <td key={o.action} className="small">{o.proposed_because}</td>)}</tr>
                  <tr><td className="strong">Predicted yield</td>{options.map((o) => <td key={o.action} className="delta">{o.predicted ? `${o.predicted.yield}% (${o.yield_range[0]}–${o.yield_range[1]})` : "unknown"}</td>)}</tr>
                  <tr><td className="strong">Total loss</td>{options.map((o) => <td key={o.action} className="delta">{o.predicted ? money(o.predicted.total_loss) : "—"}</td>)}</tr>
                  <tr><td className="strong">Savings vs continuing</td>{options.map((o) => <td key={o.action} className="delta" style={{ color: (o.savings_vs_continue ?? 0) > 0 ? "var(--pass)" : undefined }}>{o.predicted ? money(o.savings_vs_continue) : "—"}</td>)}</tr>
                  <tr><td className="strong">Downtime · reversible</td>{options.map((o) => <td key={o.action} className="small">{o.downtime_min} min · {o.reversible ? "yes" : "no"}</td>)}</tr>
                  <tr><td className="strong">Risk · confidence</td>{options.map((o) => <td key={o.action} className="small">{o.risk}{o.confidence != null ? ` · ${pct(o.confidence)}` : ""}</td>)}</tr>
                  <tr><td className="strong">Engineering constraints</td>{options.map((o) => <td key={o.action}>{statusOf(o)}</td>)}</tr>
                </tbody>
              </table>
            </div>
          </section>

          <div className="grid g2 rise">
            {options.map((o) => (
              <article key={o.action} className={`glass panel plan-card ${o.recommended ? "recommended" : ""} ${o.status === "BLOCKED" ? "blocked" : ""}`}>
                <div className="row between">
                  <div><p className="hud-label">{pid(o.action)} · proposed by Dana</p><h3 className="mt-s">{o.label}</h3></div>
                  {o.recommended ? <span className="ribbon">✓ ACM recommends</span> : statusOf(o)}
                </div>
                <p className="small dim">{o.description} <span className="faint">({o.proposed_because})</span></p>
                <div><p className="hud-label">Consequences over the shift</p>
                  <div className="stack mt-s">
                    {o.predicted ? <>
                      <div className={`cons-item ${o.predicted.yield >= cont.predicted.yield + 0.5 ? "good" : "conditional"}`}>Yield {cont.predicted.yield}% → <b>{o.predicted.yield}%</b> <span className="faint">(range {o.yield_range[0]}–{o.yield_range[1]}%)</span></div>
                      <div className="cons-item">Loss <b>{money(o.predicted.total_loss)}</b> <span className="faint">= scrap {money(o.predicted.scrap_loss)} + downtime {money(o.predicted.downtime_loss)} + cost {money(o.predicted.action_cost)}</span></div>
                      <div className="cons-item faint">Model: {o.model_note}{o.learned?.n ? ` · learned ×${o.learned.factor} from ${o.learned.n} outcome(s)` : ""}</div>
                    </> : <div className="cons-item conditional">{o.note}</div>}
                  </div>
                </div>
                <div><p className="hud-label">Checks</p>
                  <div className="stack mt-s">{o.checks.length ? o.checks.map((c: Any) => <div key={c.id} className={`cons-item ${c.result === "BLOCKED" ? "bad" : "conditional"}`}>{c.result === "BLOCKED" ? "⛔" : "⚑"} {c.id}: {c.text} → <b>{c.result}</b></div>) : <div className="cons-item good">✓ All engineering constraints pass.</div>}</div>
                </div>
                <div className="row">
                  <button className={o.recommended ? "btn-primary" : "btn"} onClick={() => { setSel(o.action); document.getElementById("sim-approve")?.scrollIntoView({ behavior: "smooth", block: "center" }); }}>Review this plan</button>
                </div>
              </article>
            ))}
          </div>

          <section id="sim-approve" className="glass panel brackets">
            <div className="panel-head"><h2 className="hud-label"><span className="acm-step">6</span> Human approval · {pid(opt.action)} · {opt.label}</h2>{statusOf(opt)}</div>
            {!v.approval && !v.executed && (
              opt.status === "BLOCKED" ? <p className="warn">This plan breaks an engineering constraint and cannot be approved.</p>
                : !opt.predicted ? <p className="warn">ACM cannot predict this plan (no consequence model), so it cannot be approved.</p>
                : <div className="row between"><p className="small dim">Approving binds you to this exact prediction and knowledge version. ACM then executes it once in the simulated fab and compares predicted with actual.</p><button className="btn-primary" onClick={approve}>Approve {pid(opt.action)} in simulation</button></div>
            )}
            {v.approval && !v.executed && (
              <div className="row between"><p className="small">✓ Approved by <b>{v.approval.approver}</b> at {v.approval.at}: <b>{v.approval.label}</b>. Plan <code>{v.approval.plan_hash}</code>.</p><button className="btn-primary" onClick={execute}>Execute once &amp; observe</button></div>
            )}
            {v.executed && <p className="small">Executed once in the simulated fab: <b>{v.executed.label}</b>. Predicted {v.executed.predicted.yield}%, observed {v.executed.actual.yield}% → <b style={{ color: v.executed.verdict === "MATCH" ? "var(--pass)" : "var(--fail)" }}>{v.executed.verdict}</b>. Details below.</p>}
          </section>
          <div className="plain"><span className="hud-label">In plain words</span><span>Green ✓ marks a predicted benefit, amber ⚠ a predicted problem, red ⛔ a blocked action. “Inferred” means the value was not measured and comes from Dana's diagnosis. Approving a plan is always yours.</span></div>
        </>
      )}
    </section>
  );
}
