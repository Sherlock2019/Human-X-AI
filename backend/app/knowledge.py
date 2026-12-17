"""Knowledge base of the digital engineer + Knowledge Capture Studio.

Everything Dana and ACM know comes from here: ontology, diagnostic rules, action library, safety
constraints, consequence models and evaluation criteria. Items extracted from an expert interview are
stored as DRAFT and are ignored by Dana and ACM until the expert approves them.
"""
from __future__ import annotations

import copy
import json
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "knowledge" / "seed.json"
DATA = ROOT / "data"
_lock = threading.Lock()

KINDS = {"rules": "Diagnostic rule", "causal": "Causal relationship", "actions": "Action",
         "constraints": "Safety constraint", "consequences": "Consequence model", "criteria": "Evaluation criterion"}


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or DATA / "knowledge.json"
        self.kb = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text())
        return json.loads(SEED.read_text())

    def save(self):
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.kb, indent=1))
            tmp.replace(self.path)

    def reset(self):
        self.kb = json.loads(SEED.read_text())
        self.save()

    def approved(self) -> dict:
        """The view Dana and ACM use: approved items only; an approved consequence model
        replaces the earlier one for the same action."""
        kb = copy.deepcopy(self.kb)
        for k in ("rules", "actions", "constraints", "criteria"):
            kb[k] = [x for x in kb[k] if x.get("status", "approved") == "approved"]
        cons = {}
        for c in kb["consequences"]:
            if c.get("status", "approved") == "approved":
                cons[c["action"]] = c
        kb["consequences"] = list(cons.values())
        kb["ontology"]["edges"] = [e for e in kb["ontology"]["edges"] if e.get("status", "approved") == "approved"]
        return kb

    # ---- studio ----------------------------------------------------------------------------
    def drafts(self) -> list[dict]:
        out = []
        for kind in ("rules", "actions", "constraints", "consequences", "criteria"):
            out += [{"kind": kind, "item": x} for x in self.kb[kind] if x.get("status") == "draft"]
        out += [{"kind": "causal", "item": e} for e in self.kb["ontology"]["edges"] if e.get("status") == "draft"]
        return out

    def add_drafts(self, items: list[dict]) -> list[dict]:
        added = []
        known_edges = {(e["from"], e["rel"], e["to"]) for e in self.kb["ontology"]["edges"]}
        for d in items:
            if d["kind"] not in KINDS:
                continue
            kind, item = d["kind"], dict(d["item"], status="draft", source="interview")
            if kind == "causal" and (item["from"], item["rel"], item["to"]) in known_edges:
                added.append({"kind": kind, "item": dict(item, status="already known")})
                continue
            coll = self.kb["ontology"]["edges"] if kind == "causal" else self.kb[kind]
            item.setdefault("id", f"X-{kind[:3].upper()}-{len(coll) + 1:02d}")
            if kind == "causal":
                self.kb["ontology"]["edges"].append(item)
            else:
                self.kb[kind].append(item)
            added.append({"kind": kind, "item": item})
        self.save()
        return added

    def _find(self, kind: str, item_id: str):
        coll = self.kb["ontology"]["edges"] if kind == "causal" else self.kb[kind]
        for x in coll:
            if x.get("id") == item_id:
                return coll, x
        raise KeyError(item_id)

    def decide(self, kind: str, item_id: str, decision: str, edited: dict | None = None) -> dict:
        coll, x = self._find(kind, item_id)
        if edited:
            x.update({k: v for k, v in edited.items() if k not in ("id", "status", "source")})
        if decision == "approve":
            x["status"] = "approved"
        elif decision == "reject":
            coll.remove(x)
            x = dict(x, status="rejected")
        else:
            raise ValueError("decision must be approve or reject")
        self.save()
        return x

    def learn(self, action: str, factor: float) -> dict:
        """Record a validated outcome: running mean of actual/predicted yield gain per action."""
        rec = self.kb.setdefault("learned", {}).setdefault(action, {"factor": 1.0, "n": 0})
        rec["factor"] = round((rec["factor"] * rec["n"] + factor) / (rec["n"] + 1), 3)
        rec["n"] += 1
        self.save()
        return rec


# ---- interview → structured knowledge (deterministic pattern extractor) ------------------------
QUESTIONS = [
    {"id": "symptoms", "q": "What symptoms tell you there is a problem, and what do they point to?", "makes": "rules"},
    {"id": "causes", "q": "What usually causes the problem? (cause → effect)", "makes": "causal"},
    {"id": "actions", "q": "What actions should be considered? (name, minutes of downtime, cost)", "makes": "actions"},
    {"id": "never", "q": "What actions must never be taken?", "makes": "constraints"},
    {"id": "after", "q": "What happens after each intervention?", "makes": "consequences"},
    {"id": "resolved", "q": "How do you know the problem is resolved?", "makes": "criteria"},
]

SAMPLE_INTERVIEW = {
    "symptoms": "When particles are above 30 per wafer, suspect chamber contamination.\n"
                "When the reflected power is above 25 W, suspect the RF generator.",
    "causes": "Calibration drift causes edge ring defects.\nA bad supplier lot causes lot specific defects.",
    "actions": "Run a seasoning lot, 15 min, $200.",
    "never": "Never continue production when the probe and the controller disagree by more than 3 °C.",
    "after": "After a controlled recalibration, about 90% of the drift is gone.",
    "resolved": "Yield above 96% on the next lot.",
}

FEATURES = [  # phrase → feature, checked in order
    (r"probe|controller|temperature (difference|offset)|disagree", "temp_offset", "abs>"),
    (r"reflected|rf power", "rf_reflected", ">"),
    (r"particle", "particles", ">"),
    (r"flow (check|deviation|error)|mfc", "flow_dev", "abs>"),
    (r"one lot|lot spread|lots? differ", "lot_spread", ">"),
    (r"edge", "edge_ratio", ">"),
    (r"cent(er|re)", "center_ratio", ">"),
    (r"cluster", "clustering", ">"),
]
CAUSES = [
    (r"drift|calibrat", "calibration_drift"), (r"\brf\b|generator|match", "rf_degradation"),
    (r"contaminat|clean|flake|particle", "chamber_contamination"), (r"mfc|flow controller|gas", "mfc_fault"),
    (r"material|supplier|incoming", "incoming_material"),
]
SYMPTOMS = [(r"edge", "edge_ring"), (r"cent(er|re)", "center_spot"), (r"cluster", "clusters"),
            (r"lot", "lot_specific")]
ACTION_WORDS = [(r"setpoint", "raise_setpoint"), (r"continue|keep running", "continue"),
                (r"recalibrat.*(temp|controller)|controlled recalibration", "recalibrate_temp"),
                (r"replace.*rf|rf generator", "replace_rf"), (r"clean", "chamber_clean"),
                (r"mfc", "recalibrate_mfc"), (r"full maintenance", "full_maintenance"),
                (r"quarantine", "quarantine_lot")]
HIDDEN = [(r"drift", "drift_c"), (r"particle|contamination", "particles"), (r"flow|mfc", "mfc_err"),
          (r"rf|power", "rf_loss"), (r"material|lot", "material")]


def _first(table, text, default=None):
    t = text.lower()
    for item in table:
        if re.search(item[0], t):
            return item[1:] if len(item) > 2 else item[1]
    return default


def _num(text):
    m = re.search(r"(-?\d+(?:\.\d+)?)", text)
    return float(m.group(1)) if m else None


def _sentences(text):
    return [s.strip() for s in re.split(r"[\n.;](?!\d)", text) if len(s.strip()) > 3]


def extract(answers: dict) -> list[dict]:
    """Turn interview answers into draft knowledge items. Sentences it cannot structure are returned
    as 'unparsed' so the expert can rephrase them; nothing is invented."""
    out = []
    for s in _sentences(answers.get("symptoms", "")):
        feat, cause, val = _first(FEATURES, s), _first(CAUSES, s.split(",")[-1]), _num(s)
        if feat and cause and val is not None:
            out.append({"kind": "rules", "item": {"title": s, "when": [{"feature": feat[0], "op": feat[1], "value": val}],
                                                  "cause": cause, "weight": 0.6}})
        else:
            out.append({"kind": "unparsed", "item": {"text": s, "question": "symptoms"}})
    for s in _sentences(answers.get("causes", "")):
        cause, sym = _first(CAUSES, s.split("cause")[0]), _first(SYMPTOMS, s.split("cause")[-1])
        if cause and sym:
            out.append({"kind": "causal", "item": {"from": sym, "rel": "indicates", "to": cause, "text": s}})
        else:
            out.append({"kind": "unparsed", "item": {"text": s, "question": "causes"}})
    for s in _sentences(answers.get("actions", "")):
        m = re.match(r"(.+?),\s*(\d+)\s*min(?:utes)?,?\s*\$?\s*(\d+)", s, re.I)
        if m:
            aid = re.sub(r"[^a-z]+", "_", m.group(1).lower()).strip("_")[:24]
            out.append({"kind": "actions", "item": {"id": aid, "label": m.group(1).strip().capitalize(),
                        "downtime_min": int(m.group(2)), "cost_usd": int(m.group(3)), "reversible": True,
                        "first_line_for": [], "description": s}})
        else:
            out.append({"kind": "unparsed", "item": {"text": s, "question": "actions"}})
    for s in _sentences(answers.get("never", "")):
        action, feat, val = _first(ACTION_WORDS, s), _first(FEATURES, s.split("when")[-1]), _num(s)
        if action and feat and val is not None and "when" in s.lower():
            item = {"text": s, "type": "max_feature", "action": action, "feature": feat[0], "op": feat[1], "value": val}
        elif action:
            item = {"text": s, "type": "forbid_action", "action": action}
        else:
            item = {"text": s, "type": "advisory"}
        out.append({"kind": "constraints", "item": item})
    for s in _sentences(answers.get("after", "")):
        action, key, pct = _first(ACTION_WORDS, s), _first(HIDDEN, s.split(",")[-1]), _num(s)
        if action and key and pct is not None:
            out.append({"kind": "consequences", "item": {"action": action, "effects": {key: round(1 - pct / 100, 3)},
                                                         "note": s}})
        else:
            out.append({"kind": "unparsed", "item": {"text": s, "question": "after"}})
    for s in _sentences(answers.get("resolved", "")):
        val = _num(s)
        if "yield" in s.lower() and val is not None:
            out.append({"kind": "criteria", "item": {"text": s, "metric": "yield", "op": ">=", "value": val}})
        else:
            out.append({"kind": "unparsed", "item": {"text": s, "question": "resolved"}})
    return out
