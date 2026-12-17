// Workflow Architecture, in the layout of SPARC's "Workflow Architecture" page (numbered steps in coloured
// bands, outputs, a dashed feedback loop). Describes only what HumanXai does today.
type Step = [title: string, text: string, tool: string];
const BANDS: { name: string; color: string; steps: Step[] }[] = [
  { name: "Train: human knowledge capture", color: "#198038", steps: [
    ["Interview", "A senior engineer answers six questions: symptoms, causes, actions, never-do rules, effects, success", "Knowledge Capture Studio"],
    ["Extract", "Answers become draft rules, actions, constraints, consequence models and criteria; unclear sentences are returned, not guessed", "deterministic parser"],
    ["Validate", "The expert approves or rejects each draft. Only approved, versioned knowledge reaches Dana and ACM", "knowledge.json · version hash"],
  ] },
  { name: "Run a task: Dana digital twin", color: "#8a3ffc", steps: [
    ["Read the plant", "Sensors, controller logs, inspection and lots for the task (synthetic fab)", "fab.py"],
    ["Check data readiness", "Completeness, missing readings, conflicts between sources; trust per feature", "Data Readiness Agent"],
    ["Diagnose", "Approved expert rules rank the root causes; missing evidence is reported as unknown", "Dana · digital_engineer.na"],
    ["Propose", "First-line actions for each likely cause, plus generic actions from the expert library", "Dana"],
  ] },
  { name: "Simulate: ACM (Action-Consequence Model)", color: "#0f62fe", steps: [
    ["Simulate on a copy", "Each proposed action runs on a copy of the estimated chamber state over the shift: yield, loss, downtime, range", "ACM · expert consequence models"],
    ["Check constraints", "Engineering constraints block unsafe plans before anyone can approve them", "SC rules"],
    ["Optimise", "The plan with the lowest predicted loss + risk among allowed plans is recommended", "decision optimisation"],
  ] },
  { name: "Decide & learn: human in the loop", color: "#0f766e", steps: [
    ["Approve", "A person approves one exact plan, bound to its prediction and knowledge version", "plan hash"],
    ["Execute once & observe", "The plan runs once in the simulated fab; predicted vs actual, MATCH or MISMATCH", "fab ground truth"],
  ] },
];
const OUTPUTS: [string, string][] = [
  ["Recommended action", "with predicted yield, loss, downtime and the constraint checks"],
  ["Predicted vs actual", "every executed plan is measured against its prediction"],
  ["Evaluation", "60 seeded incidents, three approaches, computed scores"],
  ["Human Incentives", "the trainer's incentive once the digital engineer is in full operation (draft model)"],
];

export default function Architecture() {
  let n = 0;
  const total = BANDS.reduce((s, b) => s + b.steps.length, 0);
  return (
    <div>
      <section className="card">
        <h2>HumanXai workflow: from an expert's knowledge to an approved, measured decision</h2>
        <p className="muted small">{total} steps. Nothing reaches Dana or ACM without the expert's approval, and no plan runs without a person's approval.</p>
        <div className="wf">
          {BANDS.map((b) => [
            <div key={b.name} className="wf-band" style={{ ["--band" as string]: b.color }}>{b.name}</div>,
            ...b.steps.map(([t, x, tool]) => {
              n += 1;
              return (
                <div key={t} className={`wf-step ${n === total ? "wf-last" : ""}`} style={{ ["--band" as string]: b.color }}>
                  <span className="wf-n">{n}</span><div><b>{t}</b><span>{x}</span></div><em>{tool}</em>
                </div>
              );
            }),
          ])}
          <div className="wf-outputs">{OUTPUTS.map(([t, x]) => <div key={t}><b>{t}</b><span>{x}</span></div>)}</div>
          <div className="wf-loop" style={{ gridRow: `${BANDS[0].steps.length + BANDS[1].steps.length + 4} / ${total + BANDS.length + 2}` }} aria-label="Feedback loop from outcomes back to the consequence models"><span>Feedback loop · outcomes recalibrate ACM</span></div>
        </div>
        <p className="muted small" style={{ marginTop: 16 }}><b>Feedback loop:</b> every executed plan compares predicted with actual yield. The ratio recalibrates that action's consequence model, so later predictions use it. The expert can also add or change knowledge in the Studio at any time; every change creates a new knowledge version.</p>
      </section>
      <div className="wins">
        <section className="card"><h2>A win for the fab</h2><ul><li>Lower loss per incident, unsafe actions blocked before approval</li><li>Decisions explained by rules and predicted consequences</li><li>Expertise kept after the expert retires</li></ul></section>
        <section className="card"><h2>A win for the expert</h2><ul><li>Their knowledge is reviewed, credited and versioned</li><li>Human Incentives: paid for the digital engineer they train (draft model)</li><li>They stay the approver: the AI proposes, people decide</li></ul></section>
      </div>
    </div>
  );
}
