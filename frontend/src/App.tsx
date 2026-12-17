import { useEffect, useState } from "react";
import { api, type Any } from "./api";
import Control from "./pages/Control";
import Studio from "./pages/Studio";
import Evaluation from "./pages/Evaluation";
import HowItWorks from "./pages/HowItWorks";
import IncentivesPage from "./pages/Incentives";

const PAGES = [
  { id: "studio", label: "Knowledge Capture Studio" },
  { id: "control", label: "Control Center" },
  { id: "evaluation", label: "Evaluation" },
  { id: "incentives", label: "Human Incentives" },
  { id: "how", label: "How it works" },
] as const;
type PageId = (typeof PAGES)[number]["id"];

export default function App() {
  const initial = (location.hash.slice(1) as PageId) || "studio";
  const [page, setPage] = useState<PageId>(PAGES.some((p) => p.id === initial) ? initial : "studio");
  const [status, setStatus] = useState<Any>(null);
  const go = (p: PageId) => { setPage(p); location.hash = p; window.scrollTo(0, 0); };
  const refreshStatus = () => api("/status").then(setStatus).catch(() => setStatus(null));
  useEffect(() => { refreshStatus(); }, [page]);

  return (
    <>
      <header className="top">
        <div className="brand">
          <span className="logo" aria-hidden>◉</span>
          <div>
            <div className="brand-title">HumanXai · Dana Industrial Digital Engineer</div>
            <div className="brand-sub">From human expertise to intelligent decisions and predicted consequences</div>
          </div>
        </div>
        <nav>
          {PAGES.map((p) => (
            <button key={p.id} className={page === p.id ? "tab on" : "tab"} onClick={() => go(p.id)}>
              {p.label}
              {p.id === "studio" && status?.drafts > 0 && <span className="dot">{status.drafts}</span>}
            </button>
          ))}
        </nav>
        {status && (
          <div className={`engine ${status.dana.engine}`} title={status.dana.detail}>
            {status.dana.engine === "dana" ? "● Dana runtime" : "○ Python mirror"}
          </div>
        )}
      </header>
      <main>
        {page === "control" && <Control onChange={refreshStatus} />}
        {page === "studio" && <Studio onChange={refreshStatus} />}
        {page === "evaluation" && <Evaluation />}
        {page === "incentives" && <IncentivesPage />}
        {page === "how" && <HowItWorks />}
      </main>
      <footer>
        <div><b>© 2026 Dzoan Nguyen Tran. All rights reserved.</b> HumanXai: proprietary demo, see LICENSE. No copying, redistribution or commercial use without written permission.</div>
        <div>All measurements, predictions and financial figures are synthetic demonstration values. Prototype, not affiliated with or endorsed by Aitomatic.</div>
      </footer>
    </>
  );
}
