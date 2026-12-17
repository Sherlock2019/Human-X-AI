// Human Incentives tab: the trainer's incentive for the digital engineer they built (component in Studio.tsx).
import { useEffect, useState } from "react";
import { api, type Any } from "../api";
import { Incentives } from "./Studio";

export default function IncentivesPage() {
  const [d, setD] = useState<Any>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    Promise.all([api("/studio/questions"), api("/knowledge")]).then(([q, kb]) => setD({ expert: q.expert, k: kb.kb })).catch((e) => setErr(e.message));
  }, []);
  if (!d) return <div className="card">{err || "Loading…"}</div>;
  return <div className="grid"><Incentives expert={d.expert} k={d.k} /></div>;
}
