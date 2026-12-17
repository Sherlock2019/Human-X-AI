import { useEffect, useState } from "react";
import { api, type Any } from "./api";
import Control, { type SimStep } from "./pages/Control";
import Studio from "./pages/Studio";
import Evaluation from "./pages/Evaluation";
import HowItWorks from "./pages/HowItWorks";
import IncentivesPage from "./pages/Incentives";
import Architecture from "./pages/Architecture";
import Training from "./pages/Training";

// SPARC-style left sidebar: groups of pages; the Simulation entry lists its steps with live status.
const GROUPS = [
  { group: "Train", pages: [{ id: "studio", label: "Create your digital twin expert", ico: "✎" }, { id: "training", label: "Train & validate", ico: "↻" }] },
  { group: "Run a task", pages: [{ id: "simulation", label: "Simulation", ico: "▶" }] },
  { group: "Results", pages: [{ id: "evaluation", label: "Evaluation", ico: "▦" }, { id: "incentives", label: "Human Incentives", ico: "$" }] },
  { group: "Workflow Architecture", pages: [{ id: "architecture", label: "Architecture", ico: "⌘" }, { id: "how", label: "How it works", ico: "?" }] },
] as const;
type PageId = (typeof GROUPS)[number]["pages"][number]["id"];
const ALL = GROUPS.flatMap((g) => g.pages as readonly { id: PageId; label: string }[]);
const SUB: Record<PageId, string> = {
  studio: "Job description → expert interview → structured knowledge → expert approval",
  training: "Supervised learning with a validation gate per workflow step → golden data & model settings → RLHF",
  simulation: "Give a trained task to the Dana digital twin: Dana diagnoses and proposes, ACM simulates each action, you approve",
  evaluation: "60 seeded incidents, three approaches, scored against a hidden ground truth",
  incentives: "The expert who trains a digital engineer is paid for it",
  architecture: "How a task flows from human knowledge to an approved, measured decision",
  how: "Where ACM fits, and the full architecture",
};

export default function App() {
  const h = location.hash.slice(1) === "control" ? "simulation" : (location.hash.slice(1) as PageId);
  const [page, setPage] = useState<PageId>(ALL.some((p) => p.id === h) ? h : "studio");
  const [status, setStatus] = useState<Any>(null);
  const [steps, setSteps] = useState<SimStep[]>([]);
  const go = (p: PageId) => { setPage(p); location.hash = p; window.scrollTo(0, 0); };
  const refreshStatus = () => api("/status").then(setStatus).catch(() => setStatus(null));
  useEffect(() => { refreshStatus(); }, [page]);
  const jump = (id: string) => { if (page !== "simulation") go("simulation"); setTimeout(() => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" }), 60); };

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand"><div className="logo" aria-hidden>◉</div><div><b>HumanXai</b><small>Dana Industrial<br />Digital Engineer</small></div></div>
        <nav aria-label="Pages">
          {GROUPS.map((g) => (
            <div key={g.group}>
              <div className="nav-group">{g.group}</div>
              {g.pages.map((p) => (
                <div key={p.id}>
                  <button className={`nav-a ${page === p.id ? "active" : ""}`} onClick={() => go(p.id)}>
                    <span className="ico" aria-hidden>{p.ico}</span>{p.label}
                    {p.id === "studio" && status?.drafts > 0 && <span className="dot">{status.drafts}</span>}
                  </button>
                  {p.id === "simulation" && steps.length > 0 && (
                    <div className="steps-nav" aria-label="Simulation steps">
                      {steps.map((s, i) => (
                        <button key={s.id} className={`step-a ${s.state}`} onClick={() => jump(s.id)} title={s.detail}>
                          <i>{s.state === "done" ? "✓" : i + 1}</i>{s.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          ))}
        </nav>
      </aside>
      <div>
        <header className="topbar">
          <div><div className="title">{ALL.find((p) => p.id === page)?.label}</div><div className="sub">{SUB[page]}</div></div>
          {status && <div className={`engine ${status.dana.engine}`} title={status.dana.detail}>{status.dana.engine === "dana" ? "● Dana runtime" : "○ Python mirror"}</div>}
        </header>
        <main>
          {page === "simulation" && <Control onChange={refreshStatus} onSteps={setSteps} />}
          {page === "studio" && <Studio onChange={refreshStatus} />}
          {page === "training" && <Training onChange={refreshStatus} />}
          {page === "evaluation" && <Evaluation />}
          {page === "incentives" && <IncentivesPage />}
          {page === "architecture" && <Architecture />}
          {page === "how" && <HowItWorks />}
        </main>
        <footer>
          <div><b>© 2026 Dzoan Nguyen Tran. All rights reserved.</b> HumanXai: proprietary demo, see LICENSE. No copying, redistribution or commercial use without written permission.</div>
          <div>All measurements, predictions and financial figures are synthetic demonstration values. Prototype, not affiliated with or endorsed by Aitomatic.</div>
        </footer>
      </div>
    </div>
  );
}
