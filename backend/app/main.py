"""HumanXai API: Dana Industrial Digital Engineer (Dana + ACM). Serves the built UI too."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import acm, diagnosis, evaluation, fab, knowledge, readiness, training

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT.parent / "frontend" / "dist"
RUNS = knowledge.DATA / "runs.json"

app = FastAPI(title="HumanXai · Dana Industrial Digital Engineer")
store = knowledge.Store()
_lock = threading.RLock()
state: dict = {"incident": fab.demo_incident(), "approval": None, "executed": None}
_cache: dict = {}


def _runs() -> list:
    return json.loads(RUNS.read_text()) if RUNS.exists() else []


def _save_run(run: dict):
    runs = _runs()[-49:] + [run]
    RUNS.parent.mkdir(parents=True, exist_ok=True)
    RUNS.write_text(json.dumps(runs, indent=1))


def view() -> dict:
    """Everything the control center shows for the current incident (never the hidden truth,
    until the action has been executed)."""
    with _lock:
        inc = state["incident"]
        kb = store.approved()
        key = (inc["id"], inc["seed"], acm.kb_version(kb))
        if key not in _cache:
            rd = readiness.assess(inc["observed"], (kb.get("readiness") or {}).get("spike_mad", readiness.SPIKE_MAD))
            dg = diagnosis.diagnose(rd, kb)
            cmp = acm.compare(rd["features"], dg, kb)
            for o in cmp["options"]:
                o["plan_hash"] = acm.plan_hash(inc["id"], o, key[2]) if o["predicted"] else None
            _cache.clear()
            _cache[key] = {"readiness": rd, "diagnosis": dg, "acm": cmp}
        v = _cache[key]
        obs = inc["observed"]
        return {
            "incident": {"id": inc["id"], "fab": inc["fab"], "line": inc["line"], "tool": inc["tool"],
                         "yield_now": obs["yield_now"], "target": fab.TARGET_YIELD, "wafer_map": obs["wafer_map"],
                         "lots": obs["lots"], "sensors": obs["sensors"],
                         "sensor_meta": {k: {"label": m[0], "source": m[1], "unit": m[2]} for k, m in fab.SENSORS.items()},
                         "anomaly": obs["yield_now"] < fab.TARGET_YIELD - 3},
            **v, "kb_version": key[2], "approval": state["approval"], "executed": state["executed"],
            "criteria": [c["text"] for c in kb["criteria"]],
            "economics": {"horizon_h": fab.HORIZON_H, "wafers_per_h": fab.WAFERS_PER_H, "scrap_usd": fab.SCRAP_USD,
                          "lost_margin_usd": fab.LOST_MARGIN_USD},
        }


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/status")
def status():
    kb = store.approved()
    return {"dana": diagnosis.dana_status(), "kb_version": acm.kb_version(kb),
            "counts": {k: len(kb[k]) for k in ("rules", "actions", "constraints", "consequences", "criteria")},
            "drafts": len(store.drafts()), "learned": kb.get("learned", {})}


@app.get("/api/incident")
def get_incident():
    return view()


class NewIncident(BaseModel):
    seed: int | None = None
    cause: str | None = None
    demo: bool = False


@app.post("/api/incident")
def new_incident(req: NewIncident):
    if req.cause and req.cause not in fab.CAUSES:
        raise HTTPException(400, f"cause must be one of {fab.CAUSES}")
    with _lock:
        seed = req.seed if req.seed is not None else int(time.time()) % 100000
        state["incident"] = fab.demo_incident() if req.demo else fab.make_incident(seed, cause=req.cause)
        state["approval"] = state["executed"] = None
    return view()


class Approve(BaseModel):
    action: str
    plan_hash: str
    approver: str = "Shift engineer"


@app.post("/api/approve")
def approve(req: Approve):
    v = view()
    if state["executed"]:
        raise HTTPException(409, "This incident's action was already executed (execute once). Load a new incident.")
    opt = next((o for o in v["acm"]["options"] if o["action"] == req.action), None)
    if not opt or not opt["predicted"]:
        raise HTTPException(400, "Unknown action, or no consequence model to approve against.")
    if opt["status"] == "BLOCKED":
        raise HTTPException(403, "Blocked by an engineering constraint: it cannot be approved.")
    if req.plan_hash != opt["plan_hash"]:
        raise HTTPException(409, "Stale plan: the prediction or the knowledge changed since you reviewed it. Review again.")
    with _lock:
        state["approval"] = {"action": opt["action"], "label": opt["label"], "plan_hash": opt["plan_hash"],
                             "approver": req.approver, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                             "recommended": opt["recommended"]}
    return view()


@app.post("/api/execute")
def execute():
    v = view()
    ap = state["approval"]
    if not ap:
        raise HTTPException(400, "Nothing approved yet.")
    if state["executed"]:
        raise HTTPException(409, "Already executed once.")
    opt = next(o for o in v["acm"]["options"] if o["action"] == ap["action"])
    if opt["plan_hash"] != ap["plan_hash"]:
        with _lock:
            state["approval"] = None
        raise HTTPException(409, "Stale approval: the plan changed after approval. Review and approve again.")
    inc = state["incident"]
    obs = acm.observe(inc, opt, store.approved())
    cont = next(o for o in v["acm"]["options"] if o["action"] == "continue")
    factor = acm.learning_factor(opt, obs["actual"]["yield"], cont["predicted"]["yield"])
    learned = store.learn(opt["action"], factor) if factor is not None else None
    result = obs | {"action": opt["action"], "label": opt["label"], "learned": learned, "factor": factor,
                    "true_severity": inc["truth"]["severity"],
                    "diagnosis_correct": v["diagnosis"]["top"]["cause"] == inc["truth"]["cause"]}
    with _lock:
        state["executed"] = result
    _save_run({"incident": inc["id"], "at": time.strftime("%Y-%m-%d %H:%M:%S"), "action": opt["action"],
               "predicted_yield": opt["predicted"]["yield"], "actual_yield": obs["actual"]["yield"],
               "verdict": obs["verdict"], "true_cause": inc["truth"]["cause"],
               "diagnosed": v["diagnosis"]["top"]["cause"], "factor": factor})
    return view()


@app.get("/api/runs")
def runs():
    return _runs()


class Ask(BaseModel):
    q: str


@app.post("/api/ask")
def ask(req: Ask):
    """The three live questions, answered from the current analysis (no free-text generation)."""
    v = view()
    rd, dg, cmp = v["readiness"], v["diagnosis"], v["acm"]
    inc = v["incident"]
    q = req.q.lower()
    if "why" in q or "drop" in q:
        top2 = ", ".join(f"{r['label']} {r['p']:.0%}" for r in dg["ranked"][:3])
        ans = [f"Yield is {inc['yield_now']}% against a {inc['target']}% target.",
               dg["text"], f"Ranking of causes: {top2}."]
        ans += [f"Rule {r['id']} fired: {r['title']}." for r in dg["fired"]]
        return {"kind": "root cause", "answer": ans}
    if "trust" in q or "missing" in q:
        ans = [rd["summary"], f"Data trust score {rd['trust']:.0%}; diagnosis confidence {dg['confidence']:.0%}."]
        ans += [c["detail"] for c in rd["conflicts"]]
        if any(c["between"] == ["TC1_probe", "TC2_controller"] for c in rd["conflicts"]):
            ans.append("Expert rule R-D2 says which source to trust: the independent probe, because a drifting "
                       "controller still reports its own setpoint.")
        for u in dg["unknown"]:
            ans.append(f"Rule {u['id']} could not be checked: missing {', '.join(u['missing'])}. It is counted as "
                       "unknown, never as a pass.")
        ans.append("Needs independent validation." if dg["needs_validation"] else
                   "The evidence that is available is consistent; the diagnosis can be used.")
        return {"kind": "data quality", "answer": ans}
    if "continue" in q or "what happens" in q:
        c = next(o for o in cmp["options"] if o["action"] == "continue")
        best = next((o for o in cmp["options"] if o["recommended"]), None)
        ans = [f"If production continues: predicted yield {c['predicted']['yield']}% over the shift "
               f"(range {c['yield_range'][0]}–{c['yield_range'][1]}%), total loss ${c['predicted']['total_loss']:,}."]
        ans += [f"Constraint {x['id']}: {x['text']} → {x['result']}" for x in c["checks"]]
        if best:
            ans.append(f"Instead: {cmp['why']}")
        return {"kind": "consequences", "answer": ans}
    raise HTTPException(400, "Ask one of: why did yield drop / can we trust the diagnosis / what if we continue")


# ---- knowledge & studio ----------------------------------------------------------------------
@app.get("/api/knowledge")
def get_knowledge():
    return {"kb": store.kb, "drafts": store.drafts(), "kinds": knowledge.KINDS}


@app.post("/api/knowledge/reset")
def reset_knowledge():
    store.reset()
    _cache.clear()
    return {"ok": True}


@app.get("/api/studio/questions")
def studio_questions():
    return {"questions": knowledge.QUESTIONS, "sample": knowledge.SAMPLE_INTERVIEW, "expert": store.kb["expert"]}


class Answers(BaseModel):
    answers: dict[str, str]


@app.post("/api/studio/extract")
def studio_extract(req: Answers):
    items = knowledge.extract(req.answers)
    saved = store.add_drafts([i for i in items if i["kind"] != "unparsed"])
    return {"drafts": saved, "unparsed": [i["item"] for i in items if i["kind"] == "unparsed"]}


class Decide(BaseModel):
    kind: str
    id: str
    decision: str
    edited: dict | None = None


@app.post("/api/studio/decide")
def studio_decide(req: Decide):
    try:
        item = store.decide(req.kind, req.id, req.decision, req.edited)
    except KeyError:
        raise HTTPException(404, "No such draft") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"item": item, "drafts": store.drafts()}


# ---- digital twin job description, supervised training, golden data, RLHF -------------------
LAST_TRAIN = knowledge.DATA / "training_last.json"


@app.get("/api/twin/job")
def get_job():
    return {"job": store.job(), "metrics": training.METRICS}


@app.post("/api/twin/job")
def set_job(job: dict):
    for s in job.get("workflow", []):
        if s.get("kpi") and s["kpi"] not in training.METRICS:
            raise HTTPException(400, f"Unknown KPI {s['kpi']}")
    return {"job": store.set_job(job)}


@app.get("/api/training")
def training_state():
    last = json.loads(LAST_TRAIN.read_text()) if LAST_TRAIN.exists() else None
    return {"last": last, "saved": training.saved(), "job": store.job(), "metrics": training.METRICS,
            "policy": store.approved().get("policy", training.DEFAULT_POLICY),
            "preferences": store.kb.get("preferences", []), "rlhf": store.kb.get("rlhf_log", []),
            "rlhf_pending": store.kb.get("rlhf_pending"), "expert": store.kb.get("expert")}


@app.post("/api/training/run")
def training_run():
    kb = store.approved()
    # always start from the expert's knowledge as written (not from an earlier trained model)
    kb0 = store.approved(trained=False)
    res = training.train(kb0, store.job())
    res["kb_version"] = acm.kb_version(kb)
    res["run_id"] = training.run_id(res)
    res["editable"] = training.editable(res)  # what the expert may revise
    if res["passed"]:  # what the expert reviews before the model may be saved
        res["review_pack"] = training.review_pack(kb0, res)
    LAST_TRAIN.parent.mkdir(parents=True, exist_ok=True)
    LAST_TRAIN.write_text(json.dumps(res))
    return training_state()


@app.post("/api/training/save")
def training_save():
    if not LAST_TRAIN.exists():
        raise HTTPException(400, "Run the training first.")
    res = json.loads(LAST_TRAIN.read_text())
    if not res.get("passed"):
        raise HTTPException(409, "Every validation gate must pass before the model can be saved.")
    if "rules" not in res:
        raise HTTPException(409, "This run was made by an older training version: run the training again.")
    kb = store.approved()
    try:
        settings = training.save(dict(kb, process_model=res["process_model"]), store.job(), res, acm.kb_version(kb))
    except PermissionError as e:
        raise HTTPException(409, str(e)) from None
    store.kb["trained"] = {"process_model": res["process_model"], "rules": res["rules"], "proposal_min_p": res["min_p"],
                          "readiness": {"spike_mad": res["spike_mad"]}, "saved_at": settings["saved_at"]}
    store.save()
    _cache.clear()
    _eval_cache.clear()
    return training_state()


class Revise(BaseModel):
    keep: int | None = None  # keep this iteration instead of the AI's choice
    values: dict[str, float] | None = None  # change learned values (keys from last["editable"])
    reviewer: str = "M. Tran (expert)"


@app.post("/api/training/revise")
def training_revise(req: Revise):
    """Human review: the expert overrules the AI's choices (kept iteration, learned values). Every step of
    every case is checked again; any earlier approval no longer counts (the run changed)."""
    if not LAST_TRAIN.exists():
        raise HTTPException(400, "Run the training first.")
    res = json.loads(LAST_TRAIN.read_text())
    if "model" not in res["iterations"][0]:
        raise HTTPException(409, "This run was made by an older training version: run the training again.")
    kb0 = store.approved(trained=False)
    try:
        res = training.revise(kb0, store.job(), res, req.keep, req.values, req.reviewer[:80] or "expert")
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e)) from None
    res.pop("review", None)
    res["run_id"] = training.run_id(res)
    res["editable"] = training.editable(res)
    res["review_pack"] = training.review_pack(kb0, res) if res["passed"] else None
    LAST_TRAIN.write_text(json.dumps(res))
    return training_state()


class Review(BaseModel):
    decision: str  # approve | reject
    reviewer: str = "M. Tran (expert)"
    comment: str = ""


@app.post("/api/training/review")
def training_review(req: Review):
    """Human review step between the validation gates and the save: the expert approves or rejects this run."""
    if req.decision not in ("approve", "reject"):
        raise HTTPException(400, "decision must be approve or reject")
    if not LAST_TRAIN.exists():
        raise HTTPException(400, "Run the training first.")
    res = json.loads(LAST_TRAIN.read_text())
    if not res.get("passed"):
        raise HTTPException(409, "Only a run that passed every validation gate can be reviewed.")
    res["review"] = {"decision": req.decision, "reviewer": req.reviewer[:80] or "expert", "comment": req.comment[:300],
                     "at": time.strftime("%Y-%m-%d %H:%M:%S"), "run_id": training.run_id(res)}
    LAST_TRAIN.write_text(json.dumps(res))
    return training_state()


@app.post("/api/rlhf/review")
def rlhf_review(req: Review):
    """Human review step after an RLHF update: the proposed policy goes live only when a person approves it."""
    pend = store.kb.get("rlhf_pending")
    if not pend:
        raise HTTPException(400, "No policy change is waiting for review.")
    if req.decision not in ("approve", "reject"):
        raise HTTPException(400, "decision must be approve or reject")
    if req.decision == "approve":
        store.kb["policy"] = pend["new"]
    store.kb.setdefault("rlhf_log", []).append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "old": pend["old"], "new": pend["new"],
                                                "decision": req.decision, "reviewer": req.reviewer[:80], "comment": req.comment[:300]})
    store.kb["rlhf_pending"] = None
    store.save()
    _cache.clear()
    _eval_cache.clear()
    return training_state()


class Feedback(BaseModel):
    preferred: str
    other: str
    reason: str = ""


@app.post("/api/feedback")
def feedback(req: Feedback):
    """Human preference between two simulated plans of the current incident (RLHF-style data)."""
    v = view()
    opts = {o["action"]: o for o in v["acm"]["options"] if o["predicted"] and o["status"] != "BLOCKED"}
    if req.preferred not in opts or req.other not in opts or req.preferred == req.other:
        raise HTTPException(400, "Pick two different plans that ACM could predict and that no constraint blocks.")
    feat = lambda o: {"action": o["action"], "label": o["label"], "risk": o["risk"],  # noqa: E731
                      "downtime_min": o["downtime_min"], "predicted": {"total_loss": o["predicted"]["total_loss"]}}
    p = {"incident": v["incident"]["id"], "at": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": req.reason[:300],
         "preferred_feat": feat(opts[req.preferred]), "other_feat": feat(opts[req.other]),
         "recommended": v["acm"]["recommended"]}
    store.kb.setdefault("preferences", []).append(p)
    store.save()
    return {"ok": True, "n": len(store.kb["preferences"])}


@app.post("/api/rlhf/update")
def rlhf_update():
    kb = store.approved()
    res = training.rlhf_update(kb, store.job(), store.kb.get("preferences", []))
    # a change that passes the gates is only PROPOSED: a person must approve it (POST /api/rlhf/review)
    store.kb["rlhf_pending"] = ({k: res[k] for k in ("old", "new", "agree_before", "agree_after", "n_prefs", "gates", "reason")}
                                | {"at": time.strftime("%Y-%m-%d %H:%M:%S")}) if res.get("changed") else None
    if res.get("changed"):
        res["reason"] = "Proposed: all validation gates still pass. Waiting for human approval before it goes live."
    store.save()
    _cache.clear()
    _eval_cache.clear()
    return training_state() | {"result": res}


# ---- evaluation ------------------------------------------------------------------------------
_eval_cache: dict = {}


@app.get("/api/evaluation")
def get_evaluation(n: int = evaluation.N_DEFAULT):
    n = max(10, min(n, 300))
    kb = store.approved()
    key = (n, acm.kb_version(kb))
    if key not in _eval_cache:
        _eval_cache.clear()
        _eval_cache[key] = evaluation.run(n, kb)
    return _eval_cache[key]


# ---- UI --------------------------------------------------------------------------------------
@app.exception_handler(HTTPException)
def http_error(_req, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")
