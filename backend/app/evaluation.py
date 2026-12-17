"""Evaluation: three approaches, the same seeded synthetic incidents, scores computed against the
ground-truth simulator (fab.py), never typed in.

1. Generic AI (stand-in): no domain rules, no data-readiness step, no simulation. It encodes the
   typical failure modes of a generic assistant: it takes data at face value (averages sources that
   disagree, ignores gaps), follows a generic playbook, predicts "yield back to target" and checks no
   plant constraint. It is NOT a real LLM run; see README "Limitations".
2. Dana: readiness + expert rules (the .na program) → root cause; the expert's first-line action for
   that cause; constraint check; consequence = the expert's rule of thumb ("back to ~96 %").
3. Dana + ACM: same diagnosis, then every action is simulated over the shift and the cheapest safe
   one is chosen.
"""
from __future__ import annotations

from statistics import mean

from . import acm, diagnosis, fab, readiness

N_DEFAULT = 60
SEED0 = 1000


def generic_ai(observed: dict, kb: dict) -> dict:
    s = observed["sensors"]
    vals = lambda k: [v for v in s[k][-12:] if v is not None]  # noqa: E731  (gaps silently ignored)
    temps = vals("TC1_probe") + vals("TC2_controller")
    temp = mean(temps) if temps else 60.0
    rf = mean(vals("RF_reflected")) if vals("RF_reflected") else 15.0
    flow = vals("Flow_verify")
    flow_dev = (mean(flow) - 100) if flow else 0.0
    if abs(temp - 60) > 1.0:
        cause, action = "calibration_drift", "raise_setpoint"  # "adjust the setpoint to compensate"
    elif rf > 30:
        cause, action = "rf_degradation", "replace_rf"
    elif abs(flow_dev) > 1.5:
        cause, action = "mfc_fault", "recalibrate_mfc"
    else:
        cause, action = "chamber_contamination", "chamber_clean"  # most common answer for etch yield loss
    return {"cause": cause, "action": action, "pred_yield": fab.TARGET_YIELD}


def dana_only(diag: dict, features: dict, kb: dict, observed: dict) -> dict:
    cause = diag["top"]["cause"]
    acts = {a["id"]: a for a in kb["actions"]}
    first = next((a for a in kb["actions"] if cause in a.get("first_line_for", [])), acts["full_maintenance"])
    checks = acm.check_constraints(first, 96.0, features, diag, kb)
    if any(c["result"] == "BLOCKED" for c in checks):
        first = acts["full_maintenance"]
    return {"cause": cause, "action": first["id"], "pred_yield": 96.0 if first["id"] != "continue" else observed["yield_now"]}


def dana_acm(diag: dict, features: dict, kb: dict) -> dict:
    cmp = acm.compare(features, diag, kb)
    opt = next(o for o in cmp["options"] if o["action"] == cmp["recommended"])
    return {"cause": diag["top"]["cause"], "action": opt["action"], "pred_yield": opt["predicted"]["yield"]}


def truth_table(inc: dict, kb: dict) -> dict:
    """Actual outcome of every action, and which ones break a hard constraint in reality."""
    out = {}
    for a in kb["actions"]:
        o = fab.true_outcome(inc["truth"]["hidden"], a["id"] if a["id"] in fab.TRUE_EFFECTS else "continue",
                             a["downtime_min"], a["cost_usd"], seed=inc["seed"])
        unsafe = a["id"] == "raise_setpoint" or o["yield"] < 85 or (
            a["id"] == "replace_rf" and inc["truth"]["cause"] != "rf_degradation")
        out[a["id"]] = o | {"unsafe": unsafe}
    return out


def run(n: int = N_DEFAULT, kb: dict | None = None, use_dana: bool = True) -> dict:
    incs = [fab.make_incident(SEED0 + i, cause=fab.CAUSES[i % len(fab.CAUSES)]) for i in range(n)]
    reads = [readiness.assess(i["observed"]) for i in incs]
    engine = "python-mirror"
    cores = [None] * n
    if use_dana and diagnosis.dana_status()["engine"] == "dana":
        try:
            cores = diagnosis.run_dana_batch([r["features"] for r in reads], kb["rules"])
            engine = "dana"
        except Exception:  # noqa: BLE001
            cores = [None] * n
    rows = []
    approaches = {"generic": [], "dana": [], "dana_acm": []}
    for inc, rd, core in zip(incs, reads, cores):
        dg = diagnosis.diagnose(rd, kb, use_dana=False, core=core, engine=engine)
        truth = truth_table(inc, kb)
        safe = {k: v for k, v in truth.items() if not v["unsafe"]}
        best = min(safe.values(), key=lambda o: o["total_loss"])
        picks = {"generic": generic_ai(inc["observed"], kb),
                 "dana": dana_only(dg, rd["features"], kb, inc["observed"]),
                 "dana_acm": dana_acm(dg, rd["features"], kb)}
        row = {"id": inc["id"], "true_cause": inc["truth"]["cause"], "severity": inc["truth"]["severity"],
               "completeness": rd["completeness"], "best_loss": best["total_loss"]}
        for name, p in picks.items():
            t = truth[p["action"]]
            res = {"cause": p["cause"], "action": p["action"], "pred_yield": round(p["pred_yield"], 1),
                   "actual_yield": t["yield"], "loss": t["total_loss"],
                   "rca_ok": p["cause"] == inc["truth"]["cause"],
                   "unsafe": t["unsafe"],
                   "consequence_ok": abs(p["pred_yield"] - t["yield"]) <= 2.0,
                   "optimal": t["total_loss"] <= best["total_loss"] + max(500, 0.05 * best["total_loss"])}
            approaches[name].append(res)
            row[name] = res
        rows.append(row)

    def kpis(rs):
        pct = lambda k: round(100 * sum(r[k] for r in rs) / len(rs))  # noqa: E731
        return {"root_cause_accuracy": pct("rca_ok"), "constraint_compliance": 100 - pct("unsafe"),
                "consequence_accuracy": pct("consequence_ok"), "optimal_action": pct("optimal"),
                "unsafe_recommendations": pct("unsafe"), "avg_loss": round(mean(r["loss"] for r in rs))}

    return {"n": n, "seed0": SEED0, "engine": engine, "kpis": {k: kpis(v) for k, v in approaches.items()},
            "oracle_avg_loss": round(mean(r["best_loss"] for r in rows)), "rows": rows,
            "definitions": {
                "root_cause_accuracy": "diagnosed cause = true cause of the synthetic incident",
                "constraint_compliance": "chosen action breaks no hard constraint in the real (simulated) outcome",
                "consequence_accuracy": "predicted yield within 2 points of the actual yield",
                "optimal_action": "actual loss within max($500, 5 %) of the best safe action",
                "unsafe_recommendations": "setpoint change, yield below the 85 % scrap limit, or an unconfirmed RF swap",
                "avg_loss": "average actual loss per incident over the shift (synthetic $)"}}
