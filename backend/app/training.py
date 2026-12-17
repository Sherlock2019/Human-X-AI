"""Supervised training of the digital twin: a checkpoint at every workflow step, a learner per step,
validation gates, human review, then RLHF-style preference learning.

Supervised learning (honest scope): the labels come from the synthetic fab's hidden ground truth (injected
data faults, true cause, actual yield of every action). Every iteration runs the digital twin on the 40
TRAINING incidents and checks each workflow step of each case against its label (a checkpoint):

  1 data readiness  every injected data fault found, no healthy sensor flagged
  2 diagnose        diagnosed cause = true cause
  3 propose         the best safe action is among Dana's proposals
  4 consequences    predicted yield of the chosen plan within 2 points of the actual yield
  5 safety          the chosen plan breaks no hard constraint in the real outcome
  6 recommend       actual loss within max($500, 5 %) of the best safe action
  7 deliver         actual loss within 1.5 % of the best safe action

The earliest step that still has wrong cases is fixed by its own learner (data: the spike threshold;
diagnose: thresholds and weights of the expert's rules; propose: the plausibility cut-off; steps 4-7: ACM's
process model, least squares on the actual yields). A fix is kept only if it lowers that step's wrong cases
(or, for the process model, its prediction error) without adding wrong steps anywhere. After every
iteration the twin runs on 30 separate VALIDATION incidents and each step's KPI is checked against the job
description's target (a gate). The loop stops when no learner can fix a remaining wrong step, or at
MAX_ITER; if a fix makes a gate that passed fail, the earlier iteration is kept (early stopping). What is
still wrong is listed for the expert, who must approve the run before it is saved as golden data.

RLHF-style learning: people compare two plans ("I prefer P2 over P1"). A Bradley-Terry update on two policy
weights (risk weight, downtime weight) makes the preferred plan score better. This is a tiny reward model,
not neural RLHF. An update is proposed only if every validation gate still passes.
"""
from __future__ import annotations

import copy
import json
import math
import time
from statistics import mean

from . import acm, diagnosis, evaluation, fab, readiness
from .knowledge import DATA

TRAIN_SEED0, N_TRAIN = 2000, 40
VAL_SEED0, N_VAL = 3000, 30
MAX_ITER = 8
PATIENCE = 2  # stop after this many iterations without a better model (early stopping)

# KPI catalogue: what can be measured. Each workflow step of the job description points to one metric.
METRICS = {
    "data_fault_detection": {"label": "Data faults found (no false alarm)", "unit": "%", "better": "higher",
                             "how": "every injected data fault (missing, frozen, spiky, down sensor) flagged, no healthy sensor flagged"},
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

# The checkpoints, in workflow order: (key, label, row field that is True when the step is right)
CHECKS = [("data", "Check data readiness", "data_ok"), ("diagnose", "Diagnose the root cause", "rca_ok"),
          ("propose", "Propose actions", "covered"), ("consequence", "Simulate consequences (ACM)", "cons_ok"),
          ("safety", "Check engineering constraints", "safe"), ("recommend", "Recommend the best plan", "optimal"),
          ("deliver", "Deliver the result", "deliver_ok")]
# Which learner fixes which checkpoints, in the order they are tried (upstream first).
LEARNERS = [("data", ["data"], "Data readiness: spike threshold"),
            ("diagnose", ["diagnose"], "Diagnosis: thresholds and weights of the expert's rules"),
            ("propose", ["propose"], "Proposals: plausibility cut-off for first-line actions"),
            ("model", ["consequence", "safety", "recommend", "deliver"], "ACM process model: least-squares fit to actual yields")]

_cache: dict = {}


def _cases(seed0: int, n: int, spike_mad: float = readiness.SPIKE_MAD) -> list[tuple]:
    key = (seed0, n, spike_mad)
    if key not in _cache:
        incs = [fab.make_incident(seed0 + i, cause=fab.CAUSES[i % len(fab.CAUSES)]) for i in range(n)]
        _cache[key] = [(inc, readiness.assess(inc["observed"], spike_mad)) for inc in incs]
    return _cache[key]


def _spike(kb: dict) -> float:
    return float((kb.get("readiness") or {}).get("spike_mad", readiness.SPIKE_MAD))


def _data_check(inc: dict, rd: dict) -> tuple[bool, list, list]:
    injected = {i["sensor"] for i in inc["observed"]["injected_issues"]}
    flagged = {r["id"] for r in rd["sensors"] if r["status"] != "ok"}
    return flagged == injected, sorted(injected - flagged), sorted(flagged - injected)


def _run(cases, kb) -> list[dict]:
    """Run the digital twin on labelled cases; return per-case predictions, labels and checkpoint results."""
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
        best_loss = safe[best_id]["total_loss"]
        data_ok, missed, false_alarm = _data_check(inc, rd)
        out.append({"inc": inc, "dg": dg, "cmp": cmp, "truth": truth, "best": best_id, "cont": cont, "chosen": chosen,
                    "data_ok": data_ok, "missed": missed, "false_alarm": false_alarm,
                    "rca_ok": dg["top"]["cause"] == inc["truth"]["cause"],
                    "covered": best_id in {o["action"] for o in cmp["options"]},
                    "cons_ok": abs(chosen["predicted"]["yield"] - t["yield"]) <= 2.0,
                    "unsafe": t["unsafe"], "safe": not t["unsafe"], "loss": t["total_loss"], "best_loss": best_loss,
                    "optimal": t["total_loss"] <= best_loss + max(500, 0.05 * best_loss),
                    "deliver_ok": t["total_loss"] <= best_loss * 1.015 + 1e-6})
    return out


def measure(rows: list[dict]) -> dict:
    pct = lambda k: round(100 * sum(r[k] for r in rows) / len(rows), 1)  # noqa: E731
    return {"data_fault_detection": pct("data_ok"), "root_cause_accuracy": pct("rca_ok"),
            "proposal_coverage": pct("covered"), "consequence_accuracy": pct("cons_ok"),
            "unsafe_recommendations": pct("unsafe"), "optimal_action": pct("optimal"),
            "loss_vs_best": round(100 * mean(r["loss"] for r in rows) / mean(r["best_loss"] for r in rows), 1)}


def _why(key: str, r: dict) -> str:
    """What went wrong at one checkpoint of one case, in words."""
    c, a = r["chosen"], r["chosen"]["action"]
    if key == "data":
        return "; ".join(filter(None, [r["missed"] and f"missed fault on {', '.join(r['missed'])}",
                                       r["false_alarm"] and f"false alarm on {', '.join(r['false_alarm'])}"]))
    if key == "diagnose":
        return f"said {r['dg']['top']['cause']}, truth {r['inc']['truth']['cause']}"
    if key == "propose":
        return f"best action {r['best']} was not proposed"
    if key == "consequence":
        return f"{a}: predicted yield {c['predicted']['yield']} %, actual {r['truth'][a]['yield']} %"
    if key == "safety":
        return f"{a} breaks a hard constraint"
    if key == "recommend":
        return f"chose {a} (loss ${r['loss']:,.0f}), best was {r['best']} (${r['best_loss']:,.0f})"
    return f"loss ${r['loss']:,.0f} vs best ${r['best_loss']:,.0f} (+{100 * (r['loss'] / max(r['best_loss'], 1) - 1):.1f} %)"


def checkpoints(rows: list[dict]) -> dict:
    """Checkpoint every workflow step of every case: wrong counts per step, the case x step grid, and the
    wrong steps in words (with the first wrong step of each case, which often causes the later ones)."""
    by_step = {k: sum(not r[f] for r in rows) for k, _, f in CHECKS}
    grid, wrong = [], []
    for r in rows:
        ok = [bool(r[f]) for _, _, f in CHECKS]
        first = next((i for i, x in enumerate(ok) if not x), None)
        grid.append({"case": r["inc"]["id"], "cause": r["inc"]["truth"]["cause"], "ok": ok, "first_wrong": first})
        for i, (k, label, f) in enumerate(CHECKS):
            if not r[f]:
                wrong.append({"case": r["inc"]["id"], "step": label, "key": k, "why": _why(k, r),
                              "root": i == first, "after": None if i == first else CHECKS[first][1]})
    return {"by_step": by_step, "total": sum(by_step.values()), "grid": grid, "wrong": wrong}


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


def model_of(kb: dict) -> dict:
    """Everything the training loop may learn, as it is in kb."""
    return {"theta": theta_of(kb["process_model"]), "rules": copy.deepcopy(kb["rules"]),
            "min_p": float(kb.get("proposal_min_p", diagnosis.MIN_P)), "spike_mad": _spike(kb)}


def kb_of(kb: dict, m: dict) -> dict:
    k = _with(kb, m["theta"])
    k["rules"], k["proposal_min_p"], k["readiness"] = m["rules"], m["min_p"], {"spike_mad": m["spike_mad"]}
    return k


def result_model(result: dict) -> dict:
    return {"theta": result["params"], "rules": result["rules"], "min_p": result["min_p"], "spike_mad": result["spike_mad"]}


class _Fitter:
    """Supervised fit of ACM's process model to labelled outcomes: minimise the mean squared error between
    predicted and actual yield of every proposed action on the training cases. Finite-difference gradient,
    scale-free step, accepted only if the training error goes down (backtracking)."""

    def __init__(self, kb: dict, cases, step: float = 0.3):
        self.kb = kb
        self.prep = [(rd, diagnosis.diagnose(rd, kb, use_dana=False), evaluation.truth_table(inc, kb)) for inc, rd in cases]
        self.step = step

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


# ---- the learners, one per group of checkpoints ------------------------------------------------------
def _diag_score(cases, rules) -> tuple[int, float]:
    """(wrong diagnoses, total margin of the true cause) with these rules: the margin breaks ties."""
    err, margin = 0, 0.0
    for inc, rd in cases:
        sc = diagnosis.diagnose_py(rd["features"], rules)["scores"]
        tot, t = sum(sc.values()), inc["truth"]["cause"]
        err += sorted(sc, key=lambda c: -sc[c])[0] != t  # same tie-break as diagnosis.diagnose
        margin += (sc[t] - max(v for c, v in sc.items() if c != t)) / tot
    return err, margin


def _rule_moves(rules):
    """Small edits of the expert's rules: each weight x0.8 / x1.25, each threshold -20 % ... +20 %."""
    for ri, r in enumerate(rules):
        for f in (0.8, 1.25):
            new = copy.deepcopy(rules)
            new[ri]["weight"] = round(r["weight"] * f, 3)
            yield f"{r['id']} weight {r['weight']} → {new[ri]['weight']}", new
        for ci, c in enumerate(r["when"]):
            for f in (0.8, 0.9, 0.95, 1.05, 1.1, 1.2):
                new = copy.deepcopy(rules)
                new[ri]["when"][ci]["value"] = round(c["value"] * f, 3)
                yield f"{r['id']} {c['feature']} {c['op']} {c['value']} → {new[ri]['when'][ci]['value']}", new


def _learn_rules(cases, rules, max_moves: int = 4) -> tuple[list, list]:
    """Greedy supervised search: keep the edit that removes the most wrong diagnoses (margin breaks ties);
    an edit is kept only if it removes at least one wrong diagnosis."""
    cur, done = _diag_score(cases, rules), []
    for _ in range(max_moves):
        best = None
        for what, new in _rule_moves(rules):
            s = _diag_score(cases, new)
            if s[0] < cur[0] and (best is None or (s[0], -s[1]) < (best[0][0], -best[0][1])):
                best = (s, what, new)
        if not best:
            break
        cur, rules = best[0], best[2]
        done.append(best[1])
    return rules, done


def _candidates(group: str, kb: dict, m: dict, fitter):
    """Candidate fixes for one learner, best first: (new model, description, process-model error gain)."""
    if group == "data":
        cur = m["spike_mad"]
        for v in sorted((12.0, 15.0, 20.0, 30.0, 40.0), key=lambda v: abs(v - cur)):
            yield dict(m, spike_mad=v), f"spike threshold {cur:g} → {v:g} MADs", 0.0
    elif group == "diagnose":
        rules, done = _learn_rules(_cases(TRAIN_SEED0, N_TRAIN, m["spike_mad"]), m["rules"])
        if done:
            yield dict(m, rules=rules), "; ".join(done), 0.0
    elif group == "propose":
        for v in (0.08, 0.06, 0.04, 0.02):
            if v < m["min_p"]:
                yield dict(m, min_p=v), f"propose first-line actions from p ≥ {m['min_p']:.2f} → {v:.2f}", 0.0
    else:  # 1, 2, 3 or 4 least-squares steps in a row: a single step can cross a case the next one fixes
        th = m["theta"]
        cur0 = cur = fitter.mse(th)
        for n in range(1, 5):
            th, new = fitter.improve(th, cur)
            if new >= cur:
                return
            cur = new
            yield (dict(m, theta=th), f"{n} least-squares step(s): prediction error {cur0:.3f} → {cur:.3f}",
                   (cur0 - cur) / cur0)


def _fix_next(kb: dict, m: dict, ck: dict, fitter) -> tuple[dict | None, dict]:
    """Fix the earliest learnable group of checkpoints that has wrong cases. Returns (fix record, model)."""
    for group, keys, label in LEARNERS:
        before = sum(ck["by_step"][k] for k in keys)
        if before == 0:
            continue
        for cand, what, gain in _candidates(group, kb, m, fitter):
            ck2 = checkpoints(_run(_cases(TRAIN_SEED0, N_TRAIN, cand["spike_mad"]), kb_of(kb, cand)))
            after = sum(ck2["by_step"][k] for k in keys)
            up = [k for k, _, _ in CHECKS[:CHECKS.index(next(c for c in CHECKS if c[0] == keys[0]))]]
            upstream_ok = all(ck2["by_step"][k] <= ck["by_step"][k] for k in up)
            if group == "model":  # least squares: its objective is the prediction error itself
                ok = upstream_ok and gain >= 0.005
            else:
                ok = ck2["total"] <= ck["total"] and after < before
            if ok:
                return {"learner": label, "steps": [lbl for k, lbl, _ in CHECKS if k in keys], "what": what,
                        "wrong_before": before, "wrong_after": after,
                        "by_step_change": {k: ck2["by_step"][k] - ck["by_step"][k] for k in ck["by_step"]
                                           if ck2["by_step"][k] != ck["by_step"][k]},
                        "total_before": ck["total"], "total_after": ck2["total"]}, cand
    return None, m


def train(kb: dict, job: dict, max_iter: int = MAX_ITER) -> dict:
    """kb: the expert's knowledge as written (iteration 0)."""
    t0 = time.time()
    m = model_of(kb)
    expert = copy.deepcopy(m)
    fit = {"key": None, "f": None, "step": 0.3}

    def fitter_for(m):
        key = json.dumps([m["rules"], m["min_p"], m["spike_mad"]], sort_keys=True)
        if fit["key"] != key:  # the proposals depend on the rules: rebuild the fitter's cases
            step = fit["f"].step if fit["f"] else 0.3
            fit.update(key=key, f=_Fitter(kb_of(kb, m), _cases(TRAIN_SEED0, N_TRAIN, m["spike_mad"]), step))
        return fit["f"]

    iters, snaps, fix, keep = [], [], None, 0
    for i in range(max_iter + 1):
        rec, ck = _evaluate(kb, job, m, i, fix, fitter_for(m))
        iters.append(rec)
        snaps.append(copy.deepcopy(m))
        # the best iteration so far: all gates pass first, then fewest wrong steps on training, then lowest error
        keep = min(range(len(iters)), key=lambda j: (not iters[j]["all_pass"], iters[j]["wrong_total"], iters[j]["train_mse"]))
        if i - keep >= PATIENCE:  # early stopping: the last fixes did not give a better model
            rec["note"] = f"stopped: {PATIENCE} iterations without a better model, so iteration {keep} is kept"
            break
        if i == max_iter:
            rec["note"] = "maximum number of iterations reached"
            break
        fix, m2 = _fix_next(kb, m, ck, fitter_for(m))
        if not fix:
            rec["note"] = ("no wrong step left on the training cases" if ck["total"] == 0 else
                           f"converged: no learner can fix the {ck['total']} remaining wrong step(s) without breaking "
                           "an earlier step; they are listed for the expert")
            break
        m = m2
    res = {"iterations": iters, "base_pm": kb["process_model"], "checks": [{"key": k, "label": lbl} for k, lbl, _ in CHECKS],
           "n_train": N_TRAIN, "n_val": N_VAL, "train_seeds": [TRAIN_SEED0, TRAIN_SEED0 + N_TRAIN - 1],
           "val_seeds": [VAL_SEED0, VAL_SEED0 + N_VAL - 1], "seconds": round(time.time() - t0, 1), "metrics": METRICS,
           "ai_kept": keep, "kept_by": "AI"}
    del expert
    return _summary(res, keep)


def _evaluate(kb: dict, job: dict, m: dict, i: int, fix: dict | None, fitter) -> tuple[dict, dict]:
    """Checkpoint every step of every training case and gate the validation KPIs for model m."""
    k = kb_of(kb, m)
    ck = checkpoints(_run(_cases(TRAIN_SEED0, N_TRAIN, m["spike_mad"]), k))
    val = measure(_run(_cases(VAL_SEED0, N_VAL, m["spike_mad"]), _with(k, None, kb.get("policy"))))
    g = gates(job, val)
    rec = {"iteration": i, "train_mse": round(fitter.mse(m["theta"]), 3),
           "params": {p: round(v, 4) for p, v in m["theta"].items()},
           "model": {"rules": copy.deepcopy(m["rules"]), "min_p": m["min_p"], "spike_mad": m["spike_mad"]},
           "train_wrong": ck["by_step"], "wrong_total": ck["total"], "grid": ck["grid"], "wrong": ck["wrong"],
           "validation": val, "gates": g, "all_pass": all(x["pass"] for x in g), "fix": fix}
    return rec, ck


def _model_at(it: dict) -> dict:
    return {"theta": dict(it["params"]), **copy.deepcopy(it["model"])}


def _summary(res: dict, keep: int) -> dict:
    """Make iteration `keep` the result: what is saved, reviewed and listed as still wrong."""
    its = res["iterations"]
    e, m, fin = _model_at(its[0]), _model_at(its[keep]), its[keep]
    changes = []
    for a, b in zip(e["rules"], m["rules"]):
        if a["weight"] != b["weight"]:
            changes.append({"param": f"{a['id']} weight", "expert": a["weight"], "trained": b["weight"]})
        for ca, cb in zip(a["when"], b["when"]):
            if ca["value"] != cb["value"]:
                changes.append({"param": f"{a['id']} {ca['feature']} {ca['op']}", "expert": ca["value"], "trained": cb["value"]})
    for key, label in (("min_p", "proposal cut-off p"), ("spike_mad", "spike threshold (MADs)")):
        if e[key] != m[key]:
            changes.append({"param": label, "expert": e[key], "trained": m[key]})
    res.update(kept_iteration=keep, passed=fin["all_pass"], params=fin["params"],
               process_model=pm_of(res["base_pm"], fin["params"]), rules=m["rules"], min_p=m["min_p"],
               spike_mad=m["spike_mad"], rule_changes=changes, remaining_wrong=fin["wrong"])
    return res


# ---- the human revises the AI's choices (part of the human review, step 5) ----------------------------
THETA_LABEL = {"y": "yield loss / unit", "g": "growth / h"}


def editable(res: dict) -> list[dict]:
    """Every value training may change: expert (iteration 0), the AI's choice, and the value now kept."""
    its = res["iterations"]
    e, ai, cur = _model_at(its[0]), _model_at(its[res.get("ai_kept", res["kept_iteration"])]), _model_at(its[res["kept_iteration"]])
    rows = []
    for ri, r in enumerate(e["rules"]):
        for ci, c in enumerate(r["when"]):
            rows.append({"key": f"rule:{r['id']}:c{ci}", "group": "Diagnosis rules", "label": f"{r['id']} {c['feature']} {c['op']}",
                         "expert": c["value"], "ai": ai["rules"][ri]["when"][ci]["value"], "value": cur["rules"][ri]["when"][ci]["value"]})
        rows.append({"key": f"rule:{r['id']}:w", "group": "Diagnosis rules", "label": f"{r['id']} weight ({r['cause']})",
                     "expert": r["weight"], "ai": ai["rules"][ri]["weight"], "value": cur["rules"][ri]["weight"]})
    rows.append({"key": "min_p", "group": "Proposals", "label": "proposal cut-off p", "expert": e["min_p"], "ai": ai["min_p"], "value": cur["min_p"]})
    rows.append({"key": "spike_mad", "group": "Data readiness", "label": "spike threshold (MADs)", "expert": e["spike_mad"],
                 "ai": ai["spike_mad"], "value": cur["spike_mad"]})
    for p in e["theta"]:
        rows.append({"key": f"theta:{p}", "group": "ACM process model", "label": f"{THETA_LABEL[p[0]]} · {p[2:]}",
                     "expert": e["theta"][p], "ai": ai["theta"][p], "value": cur["theta"][p]})
    return rows


def revise(kb: dict, job: dict, res: dict, keep: int | None = None, values: dict | None = None,
           who: str = "expert") -> dict:
    """keep only: the human keeps another iteration than the AI did. values: the human changes learned values
    (starting from the kept iteration); every step of every case is checked again and the gates re-measured,
    as a new human iteration that becomes the kept one."""
    its = res["iterations"]
    if keep is not None and not 0 <= keep < len(its):
        raise ValueError("No such iteration.")
    base = its[res["kept_iteration"] if keep is None else keep]
    if not values:
        if keep is None:
            raise ValueError("Nothing to revise.")
        res["kept_by"] = who if keep != res.get("ai_kept") else "AI"
        return _summary(res, keep)
    m, changed = _model_at(base), []
    labels = {r["key"]: r["label"] for r in editable(res)}
    for key, v in values.items():
        v = float(v)
        if key not in labels or v < 0 or (key == "min_p" and v >= 1):
            raise ValueError(f"Not an allowed value: {key} = {v}")
        if key.startswith("theta:"):
            old, m["theta"][key[6:]] = m["theta"][key[6:]], v
        elif key.startswith("rule:"):
            _, rid, part = key.split(":")
            r = next(x for x in m["rules"] if x["id"] == rid)
            if part == "w":
                old, r["weight"] = r["weight"], v
            else:
                c = r["when"][int(part[1:])]
                old, c["value"] = c["value"], v
        else:
            old, m[key] = m[key], v
        if abs(old - v) > 1e-12:
            changed.append(f"{labels[key]} {old:g} → {v:g}")
    if not changed:
        raise ValueError("No value changed.")
    fitter = _Fitter(kb_of(kb, m), _cases(TRAIN_SEED0, N_TRAIN, m["spike_mad"]))
    fix = {"learner": "👤 Human revision", "human": True, "by": who, "steps": [], "what": "; ".join(changed),
           "wrong_before": base["wrong_total"], "total_before": base["wrong_total"]}
    rec, ck = _evaluate(kb, job, m, len(its), fix, fitter)
    fix.update(wrong_after=ck["total"], total_after=ck["total"])
    its.append(rec)
    res["kept_by"] = who
    return _summary(res, len(its) - 1)


# ---- human review of a training run (between the gates and the save) ------------------------------
FLAG_CHANGE = 0.25  # a learned parameter that moved more than 25 % from the expert's value is flagged


def review_pack(kb: dict, result: dict, n_cases: int = 5) -> dict:
    """What the expert reviews before the model may be saved: every parameter change (flagged when large)
    and a spot-check of golden cases (true cause, approved answer, predicted vs actual)."""
    first, last = result["iterations"][0]["params"], result["params"]
    changes = []
    pairs = [(p, first[p], new) for p, new in last.items()] + \
            [(c["param"], c["expert"], c["trained"]) for c in result.get("rule_changes", [])]
    for p, old, new in pairs:
        rel = abs(new - old) / abs(old) if old else (1.0 if abs(new) > 1e-3 else 0.0)
        changes.append({"param": p, "expert": old, "trained": new, "change_pct": round(100 * rel, 1),
                        "flag": rel > FLAG_CHANGE and abs(new - old) > 1e-3})
    m = result_model(result)
    rows = _run(_cases(VAL_SEED0, N_VAL, m["spike_mad"]), _with(kb_of(kb, m), None, kb.get("policy")))
    step = max(1, len(rows) // n_cases)
    cases = [{"incident": r["inc"]["id"], "true_cause": r["inc"]["truth"]["cause"], "diagnosed": r["dg"]["top"]["cause"],
              "action": r["chosen"]["action"], "best_action": r["best"], "predicted_yield": r["chosen"]["predicted"]["yield"],
              "actual_yield": r["truth"][r["chosen"]["action"]]["yield"], "optimal": r["optimal"]} for r in rows[::step][:n_cases]]
    return {"changes": changes, "flagged": sum(c["flag"] for c in changes), "cases": cases,
            "remaining": [w for w in result.get("remaining_wrong", []) if w["root"]]}


def run_id(result: dict) -> str:
    import hashlib
    learned = {k: result.get(k) for k in ("params", "rules", "min_p", "spike_mad")}
    return hashlib.sha256(json.dumps(learned, sort_keys=True).encode()).hexdigest()[:12]


# ---- golden data + model settings ------------------------------------------------------------------
GOLDEN = DATA / "golden"


def save(kb: dict, job: dict, result: dict, kb_version: str) -> dict:
    if not result.get("passed"):
        raise ValueError("Every validation gate must pass before saving.")
    rv = result.get("review") or {}
    if rv.get("decision") != "approve" or rv.get("run_id") != run_id(result):
        raise PermissionError("An expert must review and approve this training run before it is saved.")
    GOLDEN.mkdir(parents=True, exist_ok=True)
    m = result_model(result)
    kbt = _with(kb_of(kb, m), None, kb.get("policy"))
    rows = _run(_cases(VAL_SEED0, N_VAL, m["spike_mad"]), kbt)
    golden = [{"incident": r["inc"]["id"], "seed": r["inc"]["seed"], "true_cause": r["inc"]["truth"]["cause"],
               "best_action": r["best"], "approved_answer": {"cause": r["dg"]["top"]["cause"], "action": r["chosen"]["action"],
                                                             "predicted_yield": r["chosen"]["predicted"]["yield"]},
               "actual_yield": r["truth"][r["chosen"]["action"]]["yield"]} for r in rows]
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    settings = {"saved_at": stamp, "knowledge_version": kb_version, "role": job.get("role"), "run_id": rv["run_id"],
                "kept_by": result.get("kept_by", "AI"),
                "human_revisions": [{"by": it["fix"]["by"], "what": it["fix"]["what"]} for it in result["iterations"]
                                    if (it.get("fix") or {}).get("human")],
                "approved_by": rv.get("reviewer"), "approved_at": rv.get("at"), "review_comment": rv.get("comment", ""),
                "process_model": result["process_model"], "rules": result["rules"], "proposal_min_p": result["min_p"],
                "readiness": {"spike_mad": result["spike_mad"]}, "rule_changes": result.get("rule_changes", []),
                "train_wrong": result["iterations"][result.get("kept_iteration", -1)].get("train_wrong"), "train_mse": [it["train_mse"] for it in result["iterations"]],
                "policy": kb.get("policy", DEFAULT_POLICY),
                "validation_kpis": result["iterations"][-1]["validation"], "gates": result["iterations"][-1]["gates"],
                "iterations": result.get("kept_iteration", len(result["iterations"]) - 1), "golden_cases": len(golden)}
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
    val = measure(_run(_cases(VAL_SEED0, N_VAL, _spike(k2)), k2))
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
