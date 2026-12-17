"""Job description, supervised training with validation gates, golden data, RLHF-style update, draft dedupe."""
import json

import pytest

from app import knowledge, training


@pytest.fixture()
def store(tmp_path):
    s = knowledge.Store(tmp_path / "knowledge.json")
    s.reset()
    return s


def test_extract_twice_adds_no_duplicate_drafts(store):
    items = [i for i in knowledge.extract(knowledge.SAMPLE_INTERVIEW) if i["kind"] != "unparsed"]
    store.add_drafts(items)
    n = len(store.drafts())
    store.add_drafts(items)
    assert len(store.drafts()) == n


def test_training_reaches_the_default_gates_and_lowers_the_error(store):
    kb, job = store.approved(), store.job()
    res = training.train(kb, job)
    first, last = res["iterations"][0], res["iterations"][res["kept_iteration"]]
    assert not first["all_pass"], "the untrained model should fail at least one default gate"
    assert res["passed"] and last["all_pass"]
    assert last["train_mse"] < first["train_mse"]
    # validation cases are never used for fitting
    assert set(range(res["train_seeds"][0], res["train_seeds"][1] + 1)).isdisjoint(range(res["val_seeds"][0], res["val_seeds"][1] + 1))


def test_training_checks_every_step_of_every_case_and_fixes_wrong_steps(store):
    res = training.train(store.approved(trained=False), store.job())
    its, kept = res["iterations"], res["iterations"][res["kept_iteration"]]
    steps = [c["key"] for c in res["checks"]]
    assert len(steps) == 7 and all(set(it["train_wrong"]) == set(steps) for it in its)
    assert all(len(it["grid"]) == training.N_TRAIN and all(len(g["ok"]) == 7 for g in it["grid"]) for it in its)
    assert kept["wrong_total"] < its[0]["wrong_total"], "training must leave fewer wrong steps than the expert's knowledge"
    # the earliest wrong step is fixed first by its own learner: diagnosis before the process model
    learners = [it["fix"]["learner"] for it in its if it["fix"]]
    assert learners[0].startswith("Diagnosis")
    assert its[1]["train_wrong"]["diagnose"] < its[0]["train_wrong"]["diagnose"]
    assert any(c["param"].startswith("R-D") for c in res["rule_changes"])
    # every remaining wrong step is listed with its case and reason; the review pack shows the first wrong steps
    assert len(res["remaining_wrong"]) == kept["wrong_total"]
    pack = training.review_pack(store.approved(trained=False), res)
    assert all(w["root"] for w in pack["remaining"]) and any(c["param"].startswith("R-D") for c in pack["changes"])
    # data readiness has a real KPI now (it used to have none)
    assert any(g["metric"] == "data_fault_detection" for g in kept["gates"])


def test_human_can_overrule_the_ai_choices(store, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import diagnosis, main
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "LAST_TRAIN", tmp_path / "training_last.json")
    monkeypatch.setattr(training, "DATA", tmp_path)
    monkeypatch.setattr(training, "GOLDEN", tmp_path / "golden")
    monkeypatch.setattr(diagnosis, "_dana_status", {"engine": "python-mirror", "detail": "tests"})
    c = TestClient(main.app)
    last = c.post("/api/training/run").json()["last"]
    ai = last["kept_iteration"]
    assert last["kept_by"] == "AI" and len(last["editable"]) > 20
    c.post("/api/training/review", json={"decision": "approve"})
    # keep another iteration: the human's choice wins, and the earlier approval no longer counts
    last = c.post("/api/training/revise", json={"keep": 0, "reviewer": "M. Tran"}).json()["last"]
    assert last["kept_iteration"] == 0 and last["kept_by"] == "M. Tran" and "review" not in last
    assert not last["passed"] and c.post("/api/training/save").status_code == 409
    # change learned values: a new human iteration, every step re-checked, gates re-measured
    c.post("/api/training/revise", json={"keep": ai})
    last = c.post("/api/training/revise", json={"values": {"min_p": 0.1}, "reviewer": "M. Tran"}).json()["last"]
    new = last["iterations"][-1]
    assert new["fix"]["human"] and new["fix"]["by"] == "M. Tran" and "proposal cut-off" in new["fix"]["what"]
    assert last["kept_iteration"] == new["iteration"] and last["min_p"] == 0.1 and len(new["grid"]) == training.N_TRAIN
    assert c.post("/api/training/revise", json={"values": {"min_p": 5}}).status_code == 400
    if last["passed"]:
        c.post("/api/training/review", json={"decision": "approve", "reviewer": "M. Tran"})
        st = c.post("/api/training/save").json()["saved"]["settings"]
        assert st["kept_by"] == "M. Tran" and st["human_revisions"] and st["proposal_min_p"] == 0.1


def test_saved_rules_are_used_by_the_twin(store):
    res = training.train(store.approved(trained=False), store.job())
    store.kb["trained"] = {"process_model": res["process_model"], "rules": res["rules"], "proposal_min_p": res["min_p"]}
    kb = store.approved()
    assert kb["proposal_min_p"] == res["min_p"]
    assert {r["id"]: r["when"] for r in kb["rules"]} == {r["id"]: r["when"] for r in res["rules"]}
    assert store.approved(trained=False)["rules"] != kb["rules"]


def test_save_requires_passing_gates(store, tmp_path, monkeypatch):
    monkeypatch.setattr(training, "DATA", tmp_path)
    monkeypatch.setattr(training, "GOLDEN", tmp_path / "golden")
    with pytest.raises(ValueError):
        training.save(store.approved(), store.job(), {"passed": False}, "v0")
    res = training.train(store.approved(), store.job())
    with pytest.raises(PermissionError):  # gates pass, but no human review yet
        training.save(store.approved(), store.job(), res, "v1")
    res["review"] = {"decision": "approve", "reviewer": "expert", "run_id": training.run_id(res)}
    s = training.save(store.approved(), store.job(), res, "v1")
    assert s["approved_by"] == "expert"
    golden = json.loads((tmp_path / "golden" / "golden_set.json").read_text())
    assert s["golden_cases"] == len(golden) == training.N_VAL
    assert all(g["approved_answer"]["action"] for g in golden)


def test_human_review_steps_gate_the_save_and_the_policy(store, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import diagnosis, main
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "LAST_TRAIN", tmp_path / "training_last.json")
    monkeypatch.setattr(training, "DATA", tmp_path)
    monkeypatch.setattr(training, "GOLDEN", tmp_path / "golden")
    monkeypatch.setattr(diagnosis, "_dana_status", {"engine": "python-mirror", "detail": "tests"})
    c = TestClient(main.app)
    s = c.post("/api/training/run").json()
    assert s["last"]["passed"] and s["last"]["review_pack"]["cases"]
    assert c.post("/api/training/save").status_code == 409          # human review missing
    c.post("/api/training/review", json={"decision": "reject", "comment": "check rf"})
    assert c.post("/api/training/save").status_code == 409          # rejected run cannot be saved
    c.post("/api/training/review", json={"decision": "approve", "reviewer": "M. Tran"})
    saved = c.post("/api/training/save").json()["saved"]["settings"]
    assert saved["approved_by"] == "M. Tran"
    # RLHF: a change is only proposed; it goes live after a person approves it
    store.kb["rlhf_pending"] = {"old": {"risk_weight": 300.0, "downtime_weight": 0.0},
                                "new": {"risk_weight": 420.0, "downtime_weight": 0.0}}
    store.save()
    assert c.get("/api/training").json()["policy"]["risk_weight"] == 300.0
    assert c.post("/api/rlhf/review", json={"decision": "approve"}).json()["policy"]["risk_weight"] == 420.0
    assert c.post("/api/rlhf/review", json={"decision": "approve"}).status_code == 400  # nothing pending any more


def test_rlhf_update_follows_the_preference_and_keeps_the_gates(store):
    kb, job = store.approved(), store.job()
    low_risk_slow = {"action": "full_maintenance", "risk": "Low", "downtime_min": 120, "predicted": {"total_loss": 12000}}
    high_risk_fast = {"action": "continue", "risk": "High", "downtime_min": 0, "predicted": {"total_loss": 11500}}
    prefs = [{"preferred_feat": low_risk_slow, "other_feat": high_risk_fast}] * 3
    res = training.rlhf_update(kb, job, prefs)
    assert res["new"]["risk_weight"] > res["old"]["risk_weight"]
    assert res["agree_after"] >= res["agree_before"]
    assert res["accepted"] == all(g["pass"] for g in res["gates"])
