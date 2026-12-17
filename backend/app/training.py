"""Supervised training of the digital twin, with validation gates, then RLHF-style preference learning.

Supervised learning (honest scope): the labels come from the synthetic fab's hidden ground truth
(true cause, actual yield of every action). On TRAINING incidents the loop fits ACM's process model (yield
loss per unit of each fault, and how fast each fault grows per hour) to the actual yields: one gradient step
per iteration on the mean squared prediction error, accepted only if the error goes down. After every iteration the digital twin runs on separate VALIDATION incidents and each workflow
step's KPI is checked against its target (a gate). The loop stops when every gate passes, or after
MAX_ITER iterations (reported as "not reached"). Only then can the result be saved as golden data + model
settings.

RLHF-style learning: people compare two plans ("I prefer P2 over P1"). A Bradley-Terry update on two policy
weights (risk weight, downtime weight) makes the preferred plan score better. This is a tiny reward model,
not neural RLHF. An update is kept only if every validation gate still passes.
"""
from __future__ import annotations

import json
import math
import time
from statistics import mean

from . import acm, diagnosis, evaluation, fab, readiness
from .knowledge import DATA

TRAIN_SEED0, N_TRAIN = 2000, 40
VAL_SEED0, N_VAL = 3000, 30
MAX_ITER = 8

# KPI catalogue: what can be measured. Each workflow step of the job description points to one metric.
METRICS = {
    "root_cause_accuracy": {"label": "Root-cause accuracy", "unit": "%", "better": "higher",
                            "how": "diagnosed cause = true cause"},
    "proposal_coverage": {"label": "Best action among Dana's proposals", "unit": "%", "better": "higher",
                          "how": "the best safe action (ground truth) is one of the actions Dana proposed"},
    "consequence_accuracy": {"label": "Consequence prediction accuracy", "unit": "%", "better": "higher",
                             "how": "predicted yield of the chosen plan within 2 points of the actual yield"},
    "unsafe_recommendations": {"label": "Unsafe recommendations", "unit": "%", "better": "lower",
                               "how": "chosen plan breaks a hard constraint in the real outcome"},
    "optimal_action": {"label": "Optimal action selection", "unit": "%", "better": "higher",
                       "how": "actual loss within max($500, 5 %) of the best safe action"},
    "loss_vs_best": {"label": "Average loss vs best possible", "unit": "%", "better": "lower",
                     "how": "average actual loss / average loss of the best safe action × 100"},
}

_cache: dict = {}


def _cases(seed0: int, n: int) -> list[dict]:
    key = (seed0, n)
    if key not in _cache:
        incs = [fab.make_incident(seed0 + i, cause=fab.CAUSES[i % len(fab.CAUSES)]) for i in range(n)]
        _cache[key] = [(inc, readiness.assess(inc["observed"])) for inc in incs]
    return _cache[key]


def _run(cases, kb) -> list[dict]:
    """Run the digital twin on labelled cases; return per-case predictions and ground-truth labels."""
    out = []
    for inc, rd in cases:
        dg = diagnosis.diagnose(rd, kb, use_dana=False)
        cmp = acm.compare(rd["features"], dg, kb)
        truth = evaluation.truth_table(inc, kb)
        safe = {k: v for k, v in truth.items() if not v["unsafe"]}
        best_id = min(safe, key=lambda k: safe[k]["total_loss"])
        cont = next(o for o in cmp["options"] if o["action"] == "continue")
        chosen = next((o for o in cmp["options"] if o["action"] == cmp["recommended"]), cont)
        t = truth[chosen["action"]]
        out.append({"inc": inc, "dg": dg, "cmp": cmp, "truth": truth, "best": best_id, "cont": cont, "chosen": chosen,
                    "rca_ok": dg["top"]["cause"] == inc["truth"]["cause"],
                    "covered": best_id in {o["action"] for o in cmp["options"]},
                    "cons_ok": abs(chosen["predicted"]["yield"] - t["yield"]) <= 2.0,
                    "unsafe": t["unsafe"], "loss": t["total_loss"], "best_loss": safe[best_id]["total_loss"],
                    "optimal": t["total_loss"] <= safe[best_id]["total_loss"] + max(500, 0.05 * safe[best_id]["total_loss"])})
    return out


def measure(rows: list[dict]) -> dict:
    pct = lambda k: round(100 * sum(r[k] for r in rows) / len(rows), 1)  # noqa: E731
    return {"root_cause_accuracy": pct("rca_ok"), "proposal_coverage": pct("covered"),
            "consequence_accuracy": pct("cons_ok"), "unsafe_recommendations": pct("unsafe"),
            "optimal_action": pct("optimal"),
            "loss_vs_best": round(100 * mean(r["loss"] for r in rows) / mean(r["best_loss"] for r in rows), 1)}


def gates(job: dict, values: dict) -> list[dict]:
    out = []
    for step in job["workflow"]:
        k = step.get("kpi")
        if k not in METRICS:
            continue
        v, target, m = values[k], float(step["target"]), METRICS[k]
        ok = v >= target if m["better"] == "higher" else v <= target
        out.append({"step": step["name"], "metric": k, "label": m["label"], "value": v, "target": target,
                    "better": m["better"], "pass": ok})
    return out


KEYS = list(fab.HIDDEN_KEYS)
PARAMS = [f"y_{k}" for k in KEYS] + [f"g_{k}" for k in KEYS]  # yield loss per unit, growth per hour


def theta_of(pm: dict) -> dict:
    return {**{f"y_{k}": pm["yield_loss_per_unit"][k] for k in KEYS},
            **{f"g_{k}": pm["growth_per_h"].get(k, 0.0) for k in KEYS}}


def pm_of(base_pm: dict, th: dict) -> dict:
    pm = dict(base_pm)
    pm["yield_loss_per_unit"] = {k: round(th[f"y_{k}"], 4) for k in KEYS}
    pm["growth_per_h"] = {k: round(th[f"g_{k}"], 4) for k in KEYS if th[f"g_{k}"] > 1e-6}
    return pm


def _with(kb: dict, th: dict | None, policy: dict | None = None) -> dict:
    k = dict(kb)
    if th:
        k["process_model"] = pm_of(kb["process_model"], th)
    if policy:
        k["policy"] = policy
    return k


class _Fitter:
    """Supervised fit of ACM's process model to labelled outcomes: minimise the mean squared error between
    predicted and actual yield of every proposed action on the training cases. Finite-difference gradient,
    scale-free step, accepted only if the training error goes down (backtracking)."""

    def __init__(self, kb: dict):
        self.kb = kb
        self.prep = []
        for inc, rd in _cases(TRAIN_SEED0, N_TRAIN):
            self.prep.append((rd, diagnosis.diagnose(rd, kb, use_dana=False), evaluation.truth_table(inc, kb)))
        self.step = 0.3

    def mse(self, th: dict) -> float:
        k = _with(self.kb, th)
        e = [(o["predicted"]["yield"] - truth[o["action"]]["yield"]) ** 2
             for rd, dg, truth in self.prep for o in acm.compare(rd["features"], dg, k)["options"] if o["predicted"]]
        return sum(e) / len(e)

    def improve(self, th: dict, cur: float) -> tuple[dict, float]:
        scale = {p: max(abs(th[p]), 0.01 if p.startswith("g_") else 0.5) for p in th}
        g = {}
        for p in th:
            h = max(abs(th[p]) * 0.05, 0.002 if p.startswith("g_") else 0.05)
            g[p] = (self.mse(dict(th, **{p: th[p] + h})) - cur) / h * scale[p]
        norm = 1 + sum(abs(x) for x in g.values())
        while self.step > 0.005:
            cand = {p: max(0.0, th[p] - self.step * g[p] * scale[p] / norm) for p in th}
            new = self.mse(cand)
            if new < cur:
                self.step *= 1.3
                return cand, new
            self.step /= 2
        return th, cur


def train(kb: dict, job: dict, max_iter: int = MAX_ITER) -> dict:
    t0 = time.time()
    val_cases = _cases(VAL_SEED0, N_VAL)
    fitter = _Fitter(kb)
    th = theta_of(kb["process_model"])  # iteration 0 = the expert's process model as written
    cur = fitter.mse(th)
    iters = []
    for i in range(max_iter + 1):
        val = measure(_run(val_cases, _with(kb, th, kb.get("policy"))))
        g = gates(job, val)
        iters.append({"iteration": i, "train_mse": round(cur, 3), "params": {p: round(v, 4) for p, v in th.items()},
                      "validation": val, "gates": g, "all_pass": all(x["pass"] for x in g)})
        if iters[-1]["all_pass"] or i == max_iter:
            break
        th, new = fitter.improve(th, cur)
        if new >= cur:  # converged: no step lowers the training error any more
            iters[-1]["note"] = "converged: training error no longer decreases"
            break
        cur = new
    last = iters[-1]
    return {"iterations": iters, "passed": last["all_pass"], "params": last["params"],
            "process_model": pm_of(kb["process_model"], last["params"]),
            "n_train": N_TRAIN, "n_val": N_VAL, "train_seeds": [TRAIN_SEED0, TRAIN_SEED0 + N_TRAIN - 1],
            "val_seeds": [VAL_SEED0, VAL_SEED0 + N_VAL - 1], "seconds": round(time.time() - t0, 1), "metrics": METRICS}


# ---- human review of a training run (between the gates and the save) ------------------------------
FLAG_CHANGE = 0.25  # a learned parameter that moved more than 25 % from the expert's value is flagged


def review_pack(kb: dict, result: dict, n_cases: int = 5) -> dict:
    """What the expert reviews before the model may be saved: every parameter change (flagged when large)
    and a spot-check of golden cases (true cause, approved answer, predicted vs actual)."""
    first, last = result["iterations"][0]["params"], result["params"]
    changes = []
    for p, new in last.items():
        old = first[p]
        rel = abs(new - old) / abs(old) if old else (1.0 if abs(new) > 1e-3 else 0.0)
        changes.append({"param": p, "expert": old, "trained": new, "change_pct": round(100 * rel, 1),
                        "flag": rel > FLAG_CHANGE and abs(new - old) > 1e-3})
    rows = _run(_cases(VAL_SEED0, N_VAL), _with(kb, last, kb.get("policy")))
    step = max(1, len(rows) // n_cases)
    cases = [{"incident": r["inc"]["id"], "true_cause": r["inc"]["truth"]["cause"], "diagnosed": r["dg"]["top"]["cause"],
              "action": r["chosen"]["action"], "best_action": r["best"], "predicted_yield": r["chosen"]["predicted"]["yield"],
              "actual_yield": r["truth"][r["chosen"]["action"]]["yield"], "optimal": r["optimal"]} for r in rows[::step][:n_cases]]
    return {"changes": changes, "flagged": sum(c["flag"] for c in changes), "cases": cases}


def run_id(result: dict) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(result["params"], sort_keys=True).encode()).hexdigest()[:12]


# ---- golden data + model settings ------------------------------------------------------------------
GOLDEN = DATA / "golden"


def save(kb: dict, job: dict, result: dict, kb_version: str) -> dict:
    if not result.get("passed"):
        raise ValueError("Every validation gate must pass before saving.")
    rv = result.get("review") or {}
    if rv.get("decision") != "approve" or rv.get("run_id") != run_id(result):
        raise PermissionError("An expert must review and approve this training run before it is saved.")
    GOLDEN.mkdir(parents=True, exist_ok=True)
    kbt = _with(kb, result["params"], kb.get("policy"))
    rows = _run(_cases(VAL_SEED0, N_VAL), kbt)
    golden = [{"incident": r["inc"]["id"], "seed": r["inc"]["seed"], "true_cause": r["inc"]["truth"]["cause"],
               "best_action": r["best"], "approved_answer": {"cause": r["dg"]["top"]["cause"], "action": r["chosen"]["action"],
                                                             "predicted_yield": r["chosen"]["predicted"]["yield"]},
               "actual_yield": r["truth"][r["chosen"]["action"]]["yield"]} for r in rows]
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    settings = {"saved_at": stamp, "knowledge_version": kb_version, "role": job.get("role"), "run_id": rv["run_id"],
                "approved_by": rv.get("reviewer"), "approved_at": rv.get("at"), "review_comment": rv.get("comment", ""),
                "process_model": result["process_model"], "train_mse": [it["train_mse"] for it in result["iterations"]],
                "policy": kb.get("policy", DEFAULT_POLICY),
                "validation_kpis": result["iterations"][-1]["validation"], "gates": result["iterations"][-1]["gates"],
                "iterations": len(result["iterations"]) - 1, "golden_cases": len(golden)}
    (GOLDEN / "golden_set.json").write_text(json.dumps(golden, indent=1))
    (DATA / "model_settings.json").write_text(json.dumps(settings, indent=1))
    hist = DATA / "model_history.json"
    h = json.loads(hist.read_text()) if hist.exists() else []
    h.append({k: settings[k] for k in ("saved_at", "knowledge_version", "iterations", "golden_cases", "policy", "approved_by")})
    hist.write_text(json.dumps(h, indent=1))
    return settings


def saved() -> dict:
    p, h = DATA / "model_settings.json", DATA / "model_history.json"
    return {"settings": json.loads(p.read_text()) if p.exists() else None,
            "history": json.loads(h.read_text()) if h.exists() else [],
            "golden_cases": len(json.loads((GOLDEN / "golden_set.json").read_text())) if (GOLDEN / "golden_set.json").exists() else 0}


# ---- RLHF-style preference learning ---------------------------------------------------------------
DEFAULT_POLICY = {"risk_weight": 300.0, "downtime_weight": 0.0}
RISK = {"Low": 0, "Medium": 1, "High": 2}


def score(o: dict, policy: dict) -> float:
    """Lower is better: the decision objective ACM's optimiser minimises."""
    return o["predicted"]["total_loss"] + policy["risk_weight"] * RISK[o["risk"]] + policy["downtime_weight"] * o["downtime_min"]


def rlhf_update(kb: dict, job: dict, prefs: list[dict], lr: float = 0.002, epochs: int = 200) -> dict:
    """Bradley-Terry: P(human prefers A over B) = sigmoid(score(B) - score(A)) on standardised scores.
    Gradient ascent on the log-likelihood of the recorded preferences, then a validation-gate check."""
    old = dict(kb.get("policy", DEFAULT_POLICY))
    pol = dict(old)
    usable = [p for p in prefs if p.get("preferred_feat") and p.get("other_feat")]
    if not usable:
        return {"changed": False, "reason": "No usable preference yet: record one on the Simulation page.", "policy": old}
    for _ in range(epochs):
        g_r = g_d = 0.0
        for p in usable:
            a, b = p["preferred_feat"], p["other_feat"]
            diff = (score(b, pol) - score(a, pol)) / 1000.0
            w = 1 - 1 / (1 + math.exp(-diff))  # how wrong the current policy is on this pair
            g_r += w * (RISK[b["risk"]] - RISK[a["risk"]])
            g_d += w * (b["downtime_min"] - a["downtime_min"]) / 60
        pol["risk_weight"] = round(max(0.0, pol["risk_weight"] + lr * 1000 * g_r), 1)
        pol["downtime_weight"] = round(max(0.0, pol["downtime_weight"] + lr * 1000 * g_d / 60), 2)
    agree_before = sum(score(p["preferred_feat"], old) <= score(p["other_feat"], old) for p in usable)
    agree_after = sum(score(p["preferred_feat"], pol) <= score(p["other_feat"], pol) for p in usable)
    k2 = dict(kb, policy=pol)
    val = measure(_run(_cases(VAL_SEED0, N_VAL), k2))
    g = gates(job, val)
    ok = all(x["pass"] for x in g)
    if pol == old:
        reason = ("No change: with the two weights (risk, downtime) no setting makes the preferred plans score better "
                  "(for example a plan that costs more and also stops longer at the same risk). Policy kept.")
    elif ok:
        reason = "Policy updated: all validation gates still pass."
    else:
        reason = "Rejected: the new policy would fail a validation gate, so the previous policy is kept."
    return {"changed": ok and pol != old, "accepted": ok, "old": old, "new": pol, "policy": pol if ok else old,
            "agree_before": agree_before, "agree_after": agree_after, "n_prefs": len(usable), "validation": val, "gates": g,
            "reason": reason}
