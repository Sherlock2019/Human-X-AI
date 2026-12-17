// Adapted from ACM-V2 frontend/src/components/EnvStage.tsx (same canvas engine and visual language):
// the ACM agent sends the selected action to the chamber component it changes, then consequence waves
// travel along relationships to the chamber, yield, uptime and the shift loss
// (green = benefit, amber = warning, red = blocked by a constraint, grey "?" = unknown).
import { useEffect, useMemo, useRef, useState } from "react";
import type { Any } from "../api";

export type StagePhase = "idle" | "predicted" | "approved" | "executed";
type V = { x: number; y: number };
interface Ev { kind: "action" | "wave" | "unknown"; from: string; to: string; t0: number; dur: number; effect: string; label?: string }

const NODE_W = 150, NODE_H = 46, AGENT = "__agent__";
const ease = (t: number) => (t < 0 ? 0 : t > 1 ? 1 : 1 - Math.pow(1 - t, 3));

// Chamber environment: hidden-state key → component node, plus the KPI nodes.
const OBJECTS: { id: string; name: string; key?: string; unit?: string; at: [number, number] }[] = [
  { id: "temp_controller", name: "Temp controller", key: "drift_c", unit: "°C drift", at: [0, 0] },
  { id: "rf_generator", name: "RF generator", key: "rf_loss", unit: "power loss", at: [1, 0] },
  { id: "mfc", name: "CF4 MFC", key: "mfc_err", unit: "% flow error", at: [2, 0] },
  { id: "chamber_wall", name: "Chamber walls", key: "particles", unit: "particle load", at: [3, 0] },
  { id: "wafer_lot", name: "Wafer lots", key: "material", unit: "bad-lot share", at: [4, 0] },
  { id: "chamber", name: "ETCH-07 chamber", at: [1, 1] },
  { id: "safety", name: "Safety rules", at: [3, 1] },
  { id: "yield", name: "Die yield", at: [0.5, 2] },
  { id: "uptime", name: "Line uptime", at: [2, 2] },
  { id: "loss", name: "Shift loss $", at: [3.5, 2] },
];
const RELS: [string, string, boolean?][] = [
  ["temp_controller", "chamber"], ["rf_generator", "chamber"], ["mfc", "chamber"], ["chamber_wall", "chamber"],
  ["wafer_lot", "yield"], ["chamber", "yield"], ["chamber", "uptime"], ["yield", "loss"], ["uptime", "loss"], ["chamber", "safety", true],
];
const KEY_NODE: Record<string, string> = Object.fromEntries(OBJECTS.filter((o) => o.key).map((o) => [o.key!, o.id]));
const money = (n: number) => (n < 0 ? "−$" : "$") + Math.abs(Math.round(n)).toLocaleString("en-US");

export { OBJECTS, RELS };
export function buildTimeline(o: Any, cont: Any, est: Any): { events: Ev[]; end: number; deltas: Record<string, string>; effectOf: Record<string, string> } {
  const events: Ev[] = [], deltas: Record<string, string> = {}, effectOf: Record<string, string> = {};
  if (!o) return { events, end: 0, deltas, effectOf };
  let t = 0.5;
  const targets = Object.keys(o.effects ?? {}).map((k) => KEY_NODE[k]).filter(Boolean);
  const blocked = o.status === "BLOCKED";
  if (!o.predicted) {  // no consequence model: ACM cannot see what happens
    events.push({ kind: "action", from: AGENT, to: "chamber", t0: t, dur: 0.9, effect: "action", label: o.label });
    events.push({ kind: "unknown", from: "chamber", to: "yield", t0: t + 1, dur: 0.75, effect: "unknown" });
    effectOf.yield = "unknown";
    return { events, end: t + 2.5, deltas, effectOf };
  }
  (targets.length ? targets : ["chamber"]).forEach((node, i) => {
    events.push({ kind: "action", from: AGENT, to: node, t0: t, dur: 0.9, effect: "action", label: i === 0 ? o.label : undefined });
    t += 0.7;
  });
  t += 0.3;
  for (const node of targets) {
    const key = OBJECTS.find((x) => x.id === node)!.key!;
    const before = est?.[key]?.value ?? 0, after = before * (o.effects[key] ?? 1);
    deltas[node] = `${key}: ${before.toFixed(2)} → ${after.toFixed(2)}`;
    effectOf[node] = Math.abs(after) < Math.abs(before) - 1e-9 ? "benefit" : "neutral";
    if (node !== "wafer_lot") events.push({ kind: "wave", from: node, to: "chamber", t0: t, dur: 0.75, effect: effectOf[node] });
    t += 0.35;
  }
  t += 0.3;
  const dy = o.predicted.yield - cont.predicted.yield;
  effectOf.yield = dy > 0.5 ? "benefit" : dy < -0.5 ? "warning" : "neutral";
  deltas.yield = `${cont.predicted.yield}% → ${o.predicted.yield}%`;
  events.push({ kind: "wave", from: "chamber", to: "yield", t0: t, dur: 0.75, effect: effectOf.yield });
  effectOf.uptime = o.downtime_min > 0 ? "warning" : "neutral";
  deltas.uptime = o.downtime_min > 0 ? `−${o.downtime_min} min` : "no stop";
  events.push({ kind: "wave", from: "chamber", to: "uptime", t0: t + 0.35, dur: 0.75, effect: effectOf.uptime });
  t += 1.1;
  const save = o.savings_vs_continue ?? 0;
  effectOf.loss = save > 0 ? "benefit" : save < 0 ? "warning" : "neutral";
  deltas.loss = `${money(o.predicted.total_loss)} (${save >= 0 ? "saves " : "costs "}${money(Math.abs(save))})`;
  events.push({ kind: "wave", from: "yield", to: "loss", t0: t, dur: 0.75, effect: effectOf.loss });
  events.push({ kind: "wave", from: "uptime", to: "loss", t0: t + 0.2, dur: 0.75, effect: effectOf.loss });
  t += 1.0;
  const ids = (o.checks ?? []).filter((c: Any) => c.result === "BLOCKED").map((c: Any) => c.id);
  effectOf.safety = blocked ? "blocked" : (o.checks ?? []).length ? "warning" : "benefit";
  deltas.safety = blocked ? `BLOCKED by ${ids.join(", ")}` : (o.checks ?? []).length ? "review required" : "all constraints pass";
  events.push({ kind: "wave", from: "chamber", to: "safety", t0: t, dur: 0.75, effect: effectOf.safety });
  return { events, end: t + 1.2, deltas, effectOf };
}

export function AcmStage({ options, selected, onSelect, est, phase, executed }: {
  options: Any[]; selected: string; onSelect: (id: string) => void; est: Any; phase: StagePhase; executed: Any;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const [replayKey, setReplayKey] = useState(0);
  const opt = options.find((o) => o.action === selected);
  const cont = options.find((o) => o.action === "continue");
  const tl = useMemo(() => buildTimeline(phase === "idle" ? null : opt, cont, est), [opt, cont, est, phase]);

  useEffect(() => {
    const canvas = canvasRef.current, wrap = wrapRef.current;
    if (!canvas || !wrap) return;
    const ctx = canvas.getContext("2d")!;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const css = (n: string, f: string) => getComputedStyle(wrap).getPropertyValue(n).trim() || f;
    const col = { bg: css("--bg-2", "#0f1626"), text: css("--text", "#e9edf3"), dim: css("--text-faint", "rgba(233,237,243,.55)"), border: css("--glass-border-hi", "rgba(255,255,255,.18)"), soft: css("--soft", "rgba(255,255,255,.025)"), edge: css("--edge", "rgba(255,255,255,.16)"), agent: css("--accent-dim", "rgba(52,209,196,.14)"),
      accent: css("--accent", "#34d1c4"), pass: css("--pass", "#3fcf73"), warn: css("--review", "#f5b83d"), fail: css("--fail", "#ff6b6b"),
      unknown: css("--unknown", "#a8b0c2"), blue: css("--blue", "#6aa8ff") };
    const effColor = (e?: string) => (e === "benefit" ? col.pass : e === "warning" ? col.warn : e === "blocked" ? col.fail : e === "unknown" ? col.unknown : e === "action" ? col.accent : col.blue);
    let W = 0, H = 0, raf = 0, NW = NODE_W;
    const pos: Record<string, V> = {};
    const place = () => {
      const r = wrap.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
      W = r.width; H = Math.max(330, Math.min(440, r.width * 0.7));
      canvas.width = W * dpr; canvas.height = H * dpr; canvas.style.width = `${W}px`; canvas.style.height = `${H}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      NW = Math.max(84, Math.min(NODE_W, (W - 28) / 5 - 10));
      const padX = NW / 2 + 14, top = 122, bottom = H - NODE_H / 2 - 30;
      for (const o of OBJECTS) pos[o.id] = { x: padX + (o.at[0] / 4) * (W - 2 * padX), y: top + (o.at[1] / 2) * (bottom - top) };
      pos[AGENT] = { x: 34, y: 44 };
    };
    place();
    const ro = new ResizeObserver(() => place());
    ro.observe(wrap);
    const roundRect = (x: number, y: number, w: number, h: number, r: number) => { ctx.beginPath(); ctx.roundRect(x, y, w, h, r); };
    const label = (txt: string, x: number, y: number, color: string, size = 11, weight = "600", align: CanvasTextAlign = "center") => {
      ctx.font = `${weight} ${size}px "JetBrains Mono", ui-monospace, monospace`; ctx.fillStyle = color; ctx.textAlign = align; ctx.textBaseline = "middle"; ctx.fillText(txt, x, y);
    };
    const short = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
    const start = performance.now();
    const frame = (now: number) => {
      const t = reduced ? tl.end + 10 : (now - start) / 1000;
      ctx.clearRect(0, 0, W, H);
      roundRect(6, 86, W - 12, H - 92, 14); ctx.fillStyle = col.soft; ctx.fill(); ctx.strokeStyle = col.border; ctx.setLineDash([6, 5]); ctx.lineWidth = 1; ctx.stroke(); ctx.setLineDash([]);
      label("Fab 01 · Line 03 · ETCH-07 · simulated copy", 18, 100, col.dim, 10, "600", "left");
      for (const [a0, b0, dashed] of RELS) {
        const a = pos[a0], b = pos[b0];
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
        ctx.strokeStyle = dashed ? col.unknown : col.edge; ctx.setLineDash(dashed ? [4, 5] : []); ctx.lineWidth = 1.2; ctx.stroke(); ctx.setLineDash([]);
      }
      const arrived: Record<string, boolean> = {};
      for (const e of tl.events) {
        const a = pos[e.from], b = pos[e.to];
        if (!a || !b || t < e.t0) continue;
        const p = ease((t - e.t0) / e.dur), c = effColor(e.effect);
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(a.x + (b.x - a.x) * p, a.y + (b.y - a.y) * p);
        ctx.strokeStyle = c; ctx.globalAlpha = 0.85; ctx.lineWidth = e.kind === "action" ? 3 : 2;
        ctx.setLineDash(e.kind === "unknown" ? [3, 5] : e.kind === "action" && phase === "predicted" ? [8, 6] : []); ctx.stroke(); ctx.setLineDash([]); ctx.globalAlpha = 1;
        if (p < 1) {
          const px = a.x + (b.x - a.x) * p, py = a.y + (b.y - a.y) * p;
          ctx.beginPath(); ctx.arc(px, py, e.kind === "action" ? 6 : 4.5, 0, Math.PI * 2); ctx.fillStyle = c; ctx.shadowColor = c; ctx.shadowBlur = 14; ctx.fill(); ctx.shadowBlur = 0;
          if (e.kind === "action" && e.label) label(short(e.label, 28), (a.x + px) / 2 + 8, (a.y + py) / 2 - 10, col.accent, 10, "700", "left");
        } else {
          const since = t - e.t0 - e.dur;
          if (since < 0.9 && !reduced) { ctx.beginPath(); ctx.arc(b.x, b.y, 18 + since * 60, 0, Math.PI * 2); ctx.strokeStyle = c; ctx.globalAlpha = 1 - since / 0.9; ctx.lineWidth = 2; ctx.stroke(); ctx.globalAlpha = 1; }
          arrived[e.to] = true;
        }
      }
      for (const o of OBJECTS) {
        const v = pos[o.id], hit = arrived[o.id], eff = hit ? tl.effectOf[o.id] ?? "action" : undefined;
        const observed = phase === "executed" && o.id === "yield" && executed;
        const stroke = observed ? (executed.verdict === "MATCH" ? col.pass : col.fail) : eff ? effColor(eff) : col.border;
        roundRect(v.x - NW / 2, v.y - NODE_H / 2, NW, NODE_H, 10);
        ctx.fillStyle = col.bg; ctx.fill(); ctx.lineWidth = eff || observed ? 2.2 : 1.2; ctx.strokeStyle = stroke; ctx.stroke();
        const fs = NW < 120 ? 10 : 11.5;
        label(short(o.name, Math.floor(NW / (fs * 0.62))), v.x, v.y - 8, col.text, fs, "700");
        const base = o.key ? `${est?.[o.key]?.value ?? "?"} ${o.unit}` : o.id === "yield" && cont ? `now ${cont.predicted.yield}%` : o.id === "safety" ? "constraints" : o.id === "loss" && cont ? `idle ${money(cont.predicted.total_loss)}` : "";
        const showDelta = hit && tl.deltas[o.id];
        label(short(showDelta ? tl.deltas[o.id] : base, Math.floor(NW / 6.2)), v.x, v.y + 10, showDelta ? effColor(eff) : col.dim, 9.5, showDelta ? "700" : "500");
        if (observed) label(executed.verdict === "MATCH" ? `✓ observed ${executed.actual.yield}%` : `✕ observed ${executed.actual.yield}%`, v.x, v.y + NODE_H / 2 + 11, executed.verdict === "MATCH" ? col.pass : col.fail, 10, "700");
      }
      const ag = pos[AGENT], bob = reduced ? 0 : Math.sin(now / 500) * 2;
      ctx.beginPath(); ctx.arc(ag.x, ag.y + bob, 22, 0, Math.PI * 2); ctx.fillStyle = col.agent; ctx.fill(); ctx.lineWidth = 2; ctx.strokeStyle = col.accent; ctx.stroke();
      ctx.beginPath(); ctx.arc(ag.x, ag.y + bob, 6, 0, Math.PI * 2); ctx.fillStyle = col.text; ctx.fill();
      label("ACM agent", ag.x + 34, ag.y + bob - 6, col.accent, 11, "700", "left");
      const finished = t > tl.end;
      const status = phase === "idle" ? "no plan yet: run the simulation" : phase === "predicted" ? (finished ? "prediction ready · ⏸ awaiting your approval" : "simulating on a copy…")
        : phase === "approved" ? "approved · ready to execute once" : "executed in simulation · observed";
      label(short(status, Math.floor((W - ag.x - 44) / 6.2)), ag.x + 34, ag.y + bob + 10, phase === "predicted" && finished ? col.warn : col.dim, 10, "600", "left");
      if (!reduced) raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => { cancelAnimationFrame(raf); ro.disconnect(); };
  }, [tl, phase, est, executed, cont, replayKey]);

  return (
    <section className="glass panel stage" aria-label="Environment animation">
      <div className="row between">
        <h2 className="hud-label accent">Environment · live 2D view</h2>
        <div className="row" style={{ gap: 6 }} role="group" aria-label="Plan to animate">
          {options.map((o, i) => (
            <button key={o.action} className="chip" aria-pressed={o.action === selected} title={o.label} onClick={() => onSelect(o.action)}
              style={o.action === selected ? { borderColor: "var(--accent)", color: "var(--accent)" } : undefined}>P{i + 1}</button>
          ))}
          {tl.events.length > 0 && <button className="chip" onClick={() => setReplayKey((k) => k + 1)}>↻ replay</button>}
        </div>
      </div>
      <div ref={wrapRef} className="mt-s"><canvas ref={canvasRef} role="img" aria-label={`ACM simulation of ${opt?.label ?? "no action"} on ETCH-07`} /></div>
      <div className="row tiny mt-s legend-acm" aria-hidden="true">
        <span><span style={{ color: "var(--accent)" }}>●</span> ACM action</span><span><span style={{ color: "var(--pass)" }}>●</span> benefit</span>
        <span><span style={{ color: "var(--review)" }}>●</span> warning</span><span><span style={{ color: "var(--fail)" }}>●</span> blocked</span>
        <span><span style={{ color: "var(--blue)" }}>●</span> neutral</span><span><span style={{ color: "var(--unknown)" }}>●</span> unknown</span>
      </div>
    </section>
  );
}
