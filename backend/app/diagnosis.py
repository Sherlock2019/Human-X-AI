"""Dana: the domain-expert digital engineer.

Root-cause diagnosis = approved expert rules applied to features from the Data Readiness Agent.
The reasoning core is the Dana program dana/digital_engineer.na, run by the Dana runtime when it is
installed (HX_DANA_PYTHON points to a Python that has the `dana` package). Otherwise the same rules
run in `diagnose_py`, a line-by-line Python mirror; tests check that both give the same answer.
"""
from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
from pathlib import Path

from .fab import CAUSES

ROOT = Path(__file__).resolve().parent.parent
NA_PROGRAM = ROOT / "dana" / "digital_engineer.na"
RUNNER = ROOT / "dana" / "run_dana.py"
CAUSE_LABEL = {"calibration_drift": "Temperature calibration drift", "rf_degradation": "RF generator degradation",
               "chamber_contamination": "Chamber contamination", "mfc_fault": "Gas flow (MFC) fault",
               "incoming_material": "Incoming material defect"}
PRIOR = 0.05
MIN_P = 0.10  # a cause at least this plausible gets its first-line action proposed (learnable)


def _check(cond: dict, features: dict):
    v = features.get(cond["feature"])
    if v is None:
        return None
    op, x = cond["op"], cond["value"]
    return {">": v > x, "<": v < x, ">=": v >= x, "<=": v <= x,
            "abs>": abs(v) > x, "abs<=": abs(v) <= x}[op]


def diagnose_py(features: dict, rules: list[dict]) -> dict:
    """Python mirror of digital_engineer.na → {scores, fired, unknown}."""
    scores = {c: PRIOR for c in CAUSES}
    fired, unknown = [], []
    for r in rules:
        res = [_check(c, features) for c in r["when"]]
        if any(x is False for x in res):
            continue
        if any(x is None for x in res):
            unknown.append(r["id"])
            continue
        scores[r["cause"]] += r["weight"]
        fired.append(r["id"])
    return {"scores": scores, "fired": fired, "unknown": unknown}


# ---- Dana runtime bridge -------------------------------------------------------------------------
_dana_status: dict | None = None


@functools.lru_cache(maxsize=1)
def dana_python() -> str | None:
    """A Python interpreter that can `import dana`: HX_DANA_PYTHON, the Dana venv made by
    ./start.sh dana, or the one running the app."""
    cands = [os.environ.get("HX_DANA_PYTHON"), str(Path.home() / ".cache" / "humanxai-dana" / "bin" / "python"),
             sys.executable]
    for p in filter(None, cands):
        if not Path(p).exists():
            continue
        code = "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('dana') else 1)"
        if subprocess.run([p, "-c", code], capture_output=True, timeout=30).returncode == 0:
            return p
    return None


def run_dana_batch(features_list: list[dict], rules: list[dict], timeout: float = 180) -> list[dict]:
    """Run digital_engineer.na once for many feature sets (one Dana process)."""
    py = dana_python()
    if not py:
        raise RuntimeError("Dana runtime not installed")
    payload = json.dumps({"cases": features_list, "rules": rules})
    out = subprocess.run([py, str(RUNNER), str(NA_PROGRAM)], input=payload, capture_output=True,
                         text=True, timeout=timeout, cwd=str(RUNNER.parent))
    lines = [l for l in out.stdout.splitlines() if l.startswith("HXRESULT ")]
    if out.returncode != 0 or not lines:
        raise RuntimeError((out.stderr or out.stdout)[-600:])
    return json.loads(lines[-1][len("HXRESULT "):])


def run_dana(features: dict, rules: list[dict], timeout: float = 120) -> dict:
    return run_dana_batch([features], rules, timeout)[0]


def dana_status() -> dict:
    global _dana_status
    if _dana_status is None:
        py = dana_python()
        if os.environ.get("HX_DANA", "auto") == "off" or not py:
            _dana_status = {"engine": "python-mirror", "detail": "Dana runtime not installed: the same rules run "
                            "in the Python mirror. Install it with ./start.sh dana."}
        else:
            try:
                run_dana({"edge_ratio": 3.0}, [{"id": "t", "when": [{"feature": "edge_ratio", "op": ">", "value": 2}],
                                                "cause": "calibration_drift", "weight": 0.5}])
                _dana_status = {"engine": "dana", "detail": f"Dana runtime ({py}) runs digital_engineer.na"}
            except Exception as e:  # noqa: BLE001
                _dana_status = {"engine": "python-mirror", "detail": f"Dana runtime failed, using the Python mirror: {e}"}
    return _dana_status


def diagnose(readiness: dict, kb: dict, use_dana: bool = True, core: dict | None = None,
             engine: str = "python-mirror") -> dict:
    """core: a result already computed by run_dana_batch (engine='dana'), else it is computed here."""
    features = readiness["features"]
    rules = kb["rules"]
    if core is None and use_dana and dana_status()["engine"] == "dana":
        try:
            core, engine = run_dana(features, rules), "dana"
        except Exception:  # noqa: BLE001
            core = None
    if core is None:
        core = diagnose_py(features, rules)
    total = sum(core["scores"].values())
    ranked = sorted(({"cause": c, "label": CAUSE_LABEL[c], "p": round(s / total, 3)} for c, s in core["scores"].items()),
                    key=lambda x: -x["p"])
    top = ranked[0]
    by_id = {r["id"]: r for r in rules}
    fired = [by_id[i] for i in core["fired"]]
    unknown = [dict(by_id[i], missing=[c["feature"] for c in by_id[i]["when"] if features.get(c["feature"]) is None])
               for i in core["unknown"]]
    confidence = round(top["p"] * readiness["trust"], 3)
    reasons = []
    if top["p"] < 0.6:
        reasons.append("the evidence is split between causes")
    if any(u["cause"] == top["cause"] for u in unknown):
        reasons.append("a rule about this cause could not be checked (missing data)")
    if readiness["conflicts"]:
        reasons.append("two data sources disagree")
    if readiness["completeness"] < 0.95:
        reasons.append(f"data completeness is {readiness['completeness']:.0%}")
    needs_validation = confidence < 0.6 or bool(reasons and top["p"] < 0.75)
    evidence = [f"{r['id']}: {r['title']}" for r in fired if r["cause"] == top["cause"]]
    text = (f"Probable {top['label'].lower()} ({top['p']:.0%}). "
            + (f"Evidence: {'; '.join(r['title'] for r in fired if r['cause'] == top['cause'])}. " if evidence else
               "No approved rule fired strongly. ")
            + (f"Caution: {', '.join(reasons)}. " if reasons else "")
            + ("Diagnosis requires independent validation." if needs_validation else "Diagnosis is consistent."))
    return {"engine": engine, "ranked": ranked, "top": top, "confidence": confidence, "fired": fired,
            "unknown": unknown, "needs_validation": needs_validation, "cautions": reasons, "text": text,
            "proposed": propose_actions(ranked, kb, kb.get("proposal_min_p", MIN_P))}


def propose_actions(ranked: list[dict], kb: dict, min_p: float = MIN_P) -> list[dict]:
    """Dana proposes candidate actions: the expert's first-line action for every plausible cause
    (p >= min_p), plus the generic options of the expert's library (not tied to one cause)."""
    plausible = {r["cause"]: r["p"] for r in ranked if r["p"] >= min_p}
    out = []
    for a in kb["actions"]:
        causes = [c for c in a.get("first_line_for", []) if c in plausible]
        if causes:
            out.append({"action": a["id"], "why": f"first-line action for {CAUSE_LABEL[causes[0]].lower()} "
                                                  f"({plausible[causes[0]]:.0%})"})
        elif not a.get("first_line_for"):
            out.append({"action": a["id"], "why": "generic option from the expert's action library"})
    return out
