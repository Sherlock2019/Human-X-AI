const FIT = [
  { t: "Human expert", s: "Teaches knowledge and decision-making", c: "human", f: "Knowledge Capture Studio: interview → drafts → expert approval" },
  { t: "Dana", s: "Understands the problem and proposes actions", c: "blue", f: "digital_engineer.na (Dana runtime) → ranked causes · diagnosis.propose_actions" },
  { t: "ACM", s: "Predicts the consequences of possible actions", c: "purple", f: "acm.predict: yield · loss · downtime · risk · confidence · constraints" },
  { t: "Decision optimization", s: "Selects the action that best achieves the desired outcome", c: "teal", f: "acm.compare: min risk-penalised loss over safe, modelled actions → human approval" },
];

const LAYERS = [
  { t: "Industrial environment", s: "Equipment · Sensors · Production · Quality control", c: "plain", f: "Synthetic fab simulator (fab.py): ground truth, hidden from the agents" },
  { t: "Data Readiness Agent", s: "Missing data · Frozen sensors · Spikes · Conflicting sources", c: "orange", f: "readiness.py" },
  { t: "Dana: domain-expert digital engineer", s: "Expert rules · Ontology · Root cause · Proposes candidate actions", c: "blue", f: "dana/digital_engineer.na run by the Dana runtime" },
  { t: "ACM: Action-Consequence engine", s: "Simulate each proposed action · Cost · Risk · Yield · Downtime · Confidence", c: "purple", f: "acm.py" },
  { t: "Decision optimization, validation & human approval", s: "Cheapest safe action · engineering constraints · approval bound to one exact plan", c: "teal", f: "acm.compare · plan hash · execute once" },
  { t: "Measure actual results & learn", s: "Predicted vs. actual · evaluation criteria · calibration", c: "plain", f: "acm.observe · knowledge.learn" },
];

const DIFF = [
  ["What is the problem?", "What is the problem?"],
  ["What does the documentation say?", "What is the root cause, and can I trust the data?"],
  ["What should I do?", "What are my possible actions?"],
  ["Generates a recommendation", "Predicts the consequences of each action"],
  ["Human checks the answer", "Checked against engineering constraints, then approved by a human"],
  ["Task completed", "Measures the actual outcome and learns"],
];

const STEPS: [string, string, boolean][] = [
  ["Define", "Business outcome: yield ≥ 98%, minimum loss per shift", true],
  ["Interview", "Six questions to the senior engineer", true],
  ["Extract", "Rules, causes, actions, constraints, consequences, criteria", true],
  ["Structure", "Dana-compatible knowledge: rules run in a .na program", true],
  ["Validate", "The expert approves or rejects each draft", true],
  ["Test", "Evaluation on reproducible incidents vs. the ground truth", true],
  ["Deploy", "Digital domain expert in the Control Center", true],
  ["Improve", "Outcome → calibration of the consequence models", true],
];

export default function HowItWorks() {
  return (
    <div className="grid">
      <section className="card span2">
        <h1>How it works</h1>
        <p className="lead">Humans become the teachers of AI, not only its users. HumanXai captures how a senior engineer recognises a problem, reasons, decides and judges outcomes. Dana reasons with that knowledge; ACM predicts what each action will change before anyone acts.</p>
      </section>
      <section className="card span2">
        <h2>Where ACM fits</h2>
        <div className="stack fit">
          {FIT.map((l, i) => (
            <div key={l.t}>
              <div className={`layer ${l.c}`}><b>{l.t}</b><div className="muted small">{l.s}</div><div className="mono tiny">{l.f}</div></div>
              {i < FIT.length - 1 && <div className="arrow">↓</div>}
            </div>
          ))}
        </div>
      </section>
      <section className="card">
        <h2>Full architecture</h2>
        <div className="stack">
          {LAYERS.map((l, i) => (
            <div key={l.t}>
              <div className={`layer ${l.c}`}><b>{l.t}</b><div className="muted small">{l.s}</div><div className="mono tiny">{l.f}</div></div>
              {i < LAYERS.length - 1 && <div className="arrow">↓</div>}
            </div>
          ))}
        </div>
      </section>
      <section className="card">
        <h2>What is different</h2>
        <table className="t"><thead><tr><th>Traditional AI agent</th><th>Dana + ACM digital engineer</th></tr></thead>
          <tbody>{DIFF.map(([a, b]) => <tr key={a}><td className="muted">{a}</td><td>{b}</td></tr>)}</tbody></table>
        <p><b>From knowledge-based answers to consequence-aware decisions.</b></p>
        <h2>Human-to-AI knowledge transfer</h2>
        <ol className="steps">{STEPS.map(([s, d, ok]) => <li key={s}><b>{s}</b>: {d} {ok && <span className="badge ok">in this demo</span>}</li>)}</ol>
        <h2>Limits of this prototype</h2>
        <ul className="muted small">
          <li>Synthetic fab and synthetic figures; no real tool data or MES/FDC connector.</li>
          <li>The interview extractor is a pattern parser, not an LLM.</li>
          <li>The generic-AI column of the evaluation is a scripted stand-in, not an LLM run.</li>
          <li>ACM's process model is hand-set by the expert, not trained (XGBoost is planned).</li>
        </ul>
      </section>
    </div>
  );
}
