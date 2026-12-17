"""ACM · Action-Consequence Model engine (concept from ACM-V2, applied to a fab).

For every candidate action: copy the estimated chamber state, apply the expert consequence model,
simulate the whole shift, and predict yield, loss, downtime, risk and confidence. Then check the
engineering constraints, recommend the cheapest safe action, bind the human approval to one exact
plan (hash), execute it once (in simulation), compare predicted with actual, and learn.
"""
from __future__ import annotations

import hashlib
import json
from statistics import mean

from . import fab

KEYS = fab.HIDDEN_KEYS


# ---- state estimation: what ACM believes the chamber looks like ---------------------------------
def estimate_state(features: dict, diagnosis: dict, kb: dict) -> dict:
    p = {r["cause"]: r["p"] for r in diagnosis["ranked"]}
    typ = kb["process_model"]["typical_if_unmeasured"]
    f = features
    est: dict[str, dict] = {}

    band = kb["process_model"].get("normal_band", {})

    def put(key, measured, cause):
        if measured is not None:
            if abs(measured) <= band.get(key, 0):  # inside the normal operating band: treat as healthy
                est[key] = {"value": 0.0, "basis": "measured (within normal band)"}
            else:
                est[key] = {"value": round(measured, 3), "basis": "measured"}
        else:
            est[key] = {"value": round(p.get(cause, 0) * typ[key], 3), "basis": f"inferred from diagnosis ({cause})"}

    put("drift_c", f.get("temp_offset"), "calibration_drift")
    put("rf_loss", None if f.get("rf_reflected") is None else max(0.0, (f["rf_reflected"] - 15) / 120), "rf_degradation")
    put("particles", None if f.get("particles") is None else max(0.0, (f["particles"] - 5) / 200), "chamber_contamination")
    put("mfc_err", f.get("flow_dev"), "mfc_fault")
    put("material", f["lot_spread"] / 30 if f.get("lot_spread", 0) > 3 else 0.0, "incoming_material")
    return est


# ---- the expert process model ACM simulates with -------------------------------------------------
def _yield(s: dict, pm: dict) -> float:
    loss = sum(pm["yield_loss_per_unit"][k] * abs(s[k]) for k in KEYS)
    return max(40.0, fab.TARGET_YIELD - loss)


def _grown(s: dict, h: float, pm: dict) -> dict:
    out = dict(s)
    for k, rate in pm["growth_per_h"].items():
        out[k] = out[k] + (-1 if out[k] < 0 else 1) * rate * h
    return out


def _horizon_yield(s: dict, downtime_min: float, pm: dict) -> float:
    down_h = downtime_min / 60
    n = max(1, round((fab.HORIZON_H - down_h) / fab.STEP_H))
    return mean(_yield(_grown(s, down_h + i * fab.STEP_H, pm), pm) for i in range(n))


def _apply(s: dict, effects: dict) -> dict:
    return {k: v * effects.get(k, 1.0) for k, v in s.items()}


# ---- constraints ---------------------------------------------------------------------------------
def check_constraints(action: dict, pred_yield: float | None, features: dict, diagnosis: dict, kb: dict) -> list[dict]:
    p = {r["cause"]: r["p"] for r in diagnosis["ranked"]}
    out = []
    for c in kb["constraints"]:
        t, res = c["type"], None
        if t == "forbid_action" and c.get("action") == action["id"]:
            res = "BLOCKED"
        elif t == "min_yield" and pred_yield is not None and pred_yield < c["value"]:
            res = "BLOCKED"
        elif t == "requires_cause" and c.get("action") == action["id"] and p.get(c["cause"], 0) < c["value"]:
            res = "BLOCKED"
        elif t == "max_feature" and c.get("action") == action["id"]:
            v = features.get(c["feature"])
            if v is None:
                res = "REVIEW"
            elif (abs(v) if c["op"].startswith("abs") else v) > c["value"]:
                res = "BLOCKED"
        if res:
            out.append({"id": c["id"], "text": c["text"], "result": res})
    return out


# ---- predict & compare ---------------------------------------------------------------------------
def predict(action: dict, est: dict, features: dict, diagnosis: dict, kb: dict) -> dict:
    pm = kb["process_model"]
    models = {c["action"]: c for c in kb["consequences"]}
    state = {k: est[k]["value"] for k in KEYS}
    base = {"action": action["id"], "label": action["label"], "downtime_min": action["downtime_min"],
            "cost_usd": action["cost_usd"], "reversible": action.get("reversible", True),
            "description": action.get("description", "")}
    if action["id"] not in models:
        checks = check_constraints(action, None, features, diagnosis, kb)
        return base | {"predicted": None, "risk": "Unknown", "checks": checks, "status": "NO MODEL",
                       "note": "No approved consequence model: ACM cannot predict this action, so it is never recommended."}
    effects = models[action["id"]]["effects"]
    learned = kb.get("learned", {}).get(action["id"], {"factor": 1.0, "n": 0})
    def run(scale):
        """Simulate the shift with the state scaled (1 = best estimate). The learned calibration
        factor scales the predicted yield gain over doing nothing."""
        scaled = {k: v * scale for k, v in state.items()}
        y_nothing = _horizon_yield(scaled, 0, pm)
        y = _horizon_yield(_apply(scaled, effects), action["downtime_min"], pm)
        return y_nothing + learned["factor"] * (y - y_nothing)

    y = run(1.0)
    spread = 0.25 + 0.5 * (1 - diagnosis["confidence"])  # wider when the diagnosis is uncertain
    lo, hi = sorted([run(1 + spread), run(max(0.0, 1 - spread))])
    econ = fab.economics(y, action["downtime_min"], action["cost_usd"])
    econ_lo = fab.economics(lo, action["downtime_min"], action["cost_usd"])
    checks = check_constraints(action, y, features, diagnosis, kb)
    blocked = any(c["result"] == "BLOCKED" for c in checks)
    if blocked or lo < 85:
        risk = "High"
    elif hi - lo > 4 or diagnosis["confidence"] < 0.5 or not action.get("reversible", True):
        risk = "Medium"
    else:
        risk = "Low"
    return base | {
        "predicted": econ, "yield_range": [round(lo, 1), round(hi, 1)], "worst_case_loss": econ_lo["total_loss"],
        "confidence": round(diagnosis["confidence"] * (0.9 if learned["n"] == 0 else 1.0), 2),
        "risk": risk, "checks": checks, "status": "BLOCKED" if blocked else "REVIEW" if checks else "OK",
        "learned": learned, "model_note": models[action["id"]].get("note", ""), "effects": effects,
    }


def compare(features: dict, diagnosis: dict, kb: dict) -> dict:
    """ACM predicts the consequences of the actions Dana proposed; decision optimization then selects
    the cheapest safe one (risk-penalised expected loss)."""
    est = estimate_state(features, diagnosis, kb)
    why = {p["action"]: p["why"] for p in diagnosis.get("proposed") or
           [{"action": a["id"], "why": "action library"} for a in kb["actions"]]}
    why.setdefault("continue", "baseline: do nothing")
    options = [predict(a, est, features, diagnosis, kb) | {"proposed_because": why[a["id"]]}
               for a in kb["actions"] if a["id"] in why]
    cont = next(o for o in options if o["action"] == "continue")
    for o in options:
        if o["predicted"]:
            o["savings_vs_continue"] = cont["predicted"]["total_loss"] - o["predicted"]["total_loss"]
    rank = {"Low": 0, "Medium": 1, "High": 2}
    pol = kb.get("policy") or {"risk_weight": 300.0, "downtime_weight": 0.0}  # tuned by RLHF-style feedback
    allowed = [o for o in options if o["predicted"] and o["status"] != "BLOCKED"]
    best = min(allowed, key=lambda o: (o["predicted"]["total_loss"] + pol["risk_weight"] * rank[o["risk"]]
                                       + pol["downtime_weight"] * o["downtime_min"], rank[o["risk"]])) if allowed else None
    for o in options:
        o["recommended"] = best is not None and o["action"] == best["action"]
    options.sort(key=lambda o: (o["predicted"] is None, o["predicted"]["total_loss"] if o["predicted"] else 0))
    return {"state_estimate": est, "options": options, "recommended": best["action"] if best else None,
            "n_library": len(kb["actions"]),
            "policy": pol,
            "optimization": f"minimise predicted total loss + ${pol['risk_weight']:g} per risk level"
                            + (f" + ${pol['downtime_weight']:g} per minute of downtime" if pol["downtime_weight"] else "")
                            + ", over actions that are not blocked and have a consequence model",
            "why": _why(best, cont, options) if best else "No safe action with a consequence model."}


def _why(best: dict, cont: dict, options: list[dict]) -> str:
    blocked = [o for o in options if o["status"] == "BLOCKED"]
    s = (f"{best['label']}: predicted yield {best['predicted']['yield']}% for a total loss of "
         f"${best['predicted']['total_loss']:,}, ${best.get('savings_vs_continue', 0):,} less than continuing. "
         f"Risk {best['risk'].lower()}.")
    if blocked:
        rules = sorted({c["id"] for o in blocked for c in o["checks"] if c["result"] == "BLOCKED"})
        s += f" {len(blocked)} action(s) blocked by engineering constraints ({', '.join(rules)})."
    return s


# ---- approval, execution, observation -----------------------------------------------------------
def plan_hash(incident_id: str, option: dict, kb_version: str) -> str:
    body = json.dumps({"incident": incident_id, "action": option["action"], "predicted": option["predicted"],
                       "kb": kb_version}, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def kb_version(kb: dict) -> str:
    return hashlib.sha256(json.dumps(kb, sort_keys=True).encode()).hexdigest()[:12]


def observe(incident: dict, option: dict, kb: dict) -> dict:
    """Execute once in the simulated plant and compare predicted with actual."""
    hidden = incident["truth"]["hidden"]
    actual = fab.true_outcome(hidden, option["action"], option["downtime_min"], option["cost_usd"], seed=incident["seed"])
    pred = option["predicted"]
    dy = round(actual["yield"] - pred["yield"], 1)
    verdict = "MATCH" if abs(dy) <= 2.0 else "MISMATCH"
    after = fab.apply_effects(hidden, fab.TRUE_EFFECTS.get(option["action"], {}))
    measured = {"yield": actual["yield"], "temp_offset": round(after["drift_c"], 2)}
    criteria = []
    for c in kb["criteria"]:
        v = measured.get(c["metric"])
        if v is None:
            ok = None
        elif c["op"] == ">=":
            ok = v >= c["value"]
        elif c["op"] == "abs<=":
            ok = abs(v) <= c["value"]
        else:
            ok = None
        criteria.append({"id": c["id"], "text": c["text"], "result": "PASS" if ok else "FAIL" if ok is False else "UNKNOWN",
                         "measured": v})
    return {"actual": actual, "predicted": pred, "yield_error": dy, "loss_error": actual["total_loss"] - pred["total_loss"],
            "verdict": verdict, "criteria": criteria, "true_cause": incident["truth"]["cause"]}


def learning_factor(option: dict, actual_yield: float, cont_pred_yield: float) -> float | None:
    """actual / predicted yield gain over 'continue'; None when the action predicts no gain."""
    gain = option["predicted"]["yield"] - cont_pred_yield
    if abs(gain) < 1.0:
        return None
    return max(0.3, min(1.7, (actual_yield - cont_pred_yield) / gain))
