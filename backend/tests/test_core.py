import pytest

from app import acm, diagnosis, evaluation, fab, knowledge, readiness


@pytest.fixture()
def store(tmp_path):
    return knowledge.Store(tmp_path / "kb.json")


@pytest.fixture()
def demo(store):
    inc = fab.demo_incident()
    rd = readiness.assess(inc["observed"])
    kb = store.approved()
    dg = diagnosis.diagnose(rd, kb, use_dana=False)
    return inc, rd, kb, dg


def test_demo_incident_matches_the_story(demo):
    inc, rd, _, dg = demo
    assert 80 <= inc["observed"]["yield_now"] <= 84
    assert 0.89 <= rd["completeness"] <= 0.93
    assert any(c["between"] == ["TC1_probe", "TC2_controller"] for c in rd["conflicts"])
    assert dg["top"]["cause"] == "calibration_drift"
    assert {r["id"] for r in dg["fired"]} >= {"R-D1", "R-D2"}


def test_incidents_are_reproducible():
    assert fab.make_incident(7) == fab.make_incident(7)


def test_missing_source_makes_feature_unknown_not_guessed(store):
    inc = fab.make_incident(5, cause="calibration_drift", severity=0.8,
                            issues=[{"type": "source_down", "sensor": "TC1_probe"}])
    rd = readiness.assess(inc["observed"])
    assert rd["features"]["temp_offset"] is None
    dg = diagnosis.diagnose(rd, store.approved(), use_dana=False)
    assert "R-D2" in [u["id"] for u in dg["unknown"]]
    assert "R-D2" not in [r["id"] for r in dg["fired"]]


def test_frozen_sensor_is_failed():
    inc = fab.make_incident(9, cause="rf_degradation", issues=[{"type": "flatline", "sensor": "RF_reflected"}])
    rd = readiness.assess(inc["observed"])
    rf = next(s for s in rd["sensors"] if s["id"] == "RF_reflected")
    assert rf["status"] == "failed" and rd["features"]["rf_reflected"] is None


def test_acm_recommends_safe_cheapest_action(demo):
    _, rd, kb, dg = demo
    cmp = acm.compare(rd["features"], dg, kb)
    by = {o["action"]: o for o in cmp["options"]}
    assert cmp["recommended"] == "recalibrate_temp"
    assert by["raise_setpoint"]["status"] == "BLOCKED"  # SC-1
    assert by["continue"]["status"] == "BLOCKED"        # SC-2 scrap limit
    assert by["recalibrate_temp"]["savings_vs_continue"] > 10000


def test_dana_proposes_acm_predicts_only_proposals(demo):
    _, rd, kb, dg = demo
    proposed = {p["action"] for p in dg["proposed"]}
    assert "recalibrate_temp" in proposed and {"continue", "full_maintenance"} <= proposed
    assert "recalibrate_mfc" not in proposed  # MFC fault is not plausible here (3 %)
    cmp = acm.compare(rd["features"], dg, kb)
    assert {o["action"] for o in cmp["options"]} == proposed
    assert all(o["proposed_because"] for o in cmp["options"])


def test_prediction_close_to_actual_on_demo(demo):
    inc, rd, kb, dg = demo
    cmp = acm.compare(rd["features"], dg, kb)
    rec = next(o for o in cmp["options"] if o["recommended"])
    obs = acm.observe(inc, rec, kb)
    assert obs["verdict"] == "MATCH"


def test_studio_drafts_are_ignored_until_approved(store, demo):
    _, rd, _, dg = demo
    items = knowledge.extract(knowledge.SAMPLE_INTERVIEW)
    kinds = {i["kind"] for i in items}
    assert {"rules", "causal", "actions", "constraints", "consequences", "criteria"} <= kinds
    assert not [i for i in items if i["kind"] == "unparsed"]
    added = store.add_drafts(items)
    before = acm.compare(rd["features"], dg, store.approved())
    assert "run_a_seasoning_lot" not in [o["action"] for o in before["options"]]
    # approve the new action (no consequence model) and the expert's recalibration consequence model
    store.decide("actions", "run_a_seasoning_lot", "approve")
    cons = next(a["item"] for a in added if a["kind"] == "consequences")
    store.decide("consequences", cons["id"], "approve")
    kb2 = store.approved()
    dg2 = diagnosis.diagnose(rd, kb2, use_dana=False)  # the app re-diagnoses when knowledge changes
    after = acm.compare(rd["features"], dg2, kb2)
    by = {o["action"]: o for o in after["options"]}
    assert by["run_a_seasoning_lot"]["status"] == "NO MODEL" and not by["run_a_seasoning_lot"]["recommended"]
    old = next(o for o in before["options"] if o["action"] == "recalibrate_temp")["predicted"]["yield"]
    assert by["recalibrate_temp"]["predicted"]["yield"] > old  # 90 % drift removal instead of 85 %


def test_max_feature_constraint_from_interview_blocks_action(store, demo):
    _, rd, _, dg = demo
    added = store.add_drafts(knowledge.extract({"never": knowledge.SAMPLE_INTERVIEW["never"]}))
    c = added[0]["item"]
    assert c["type"] == "max_feature" and c["action"] == "continue"
    store.decide("constraints", c["id"], "approve")
    by = {o["action"]: o for o in acm.compare(rd["features"], dg, store.approved())["options"]}
    assert c["id"] in [x["id"] for x in by["continue"]["checks"] if x["result"] == "BLOCKED"]


def test_evaluation_is_deterministic_and_safe(store):
    kb = store.approved()
    a = evaluation.run(30, kb, use_dana=False)
    b = evaluation.run(30, kb, use_dana=False)
    assert a["kpis"] == b["kpis"]
    assert a["kpis"]["dana_acm"]["unsafe_recommendations"] == 0
    assert a["kpis"]["dana_acm"]["avg_loss"] <= a["kpis"]["generic"]["avg_loss"]


@pytest.mark.skipif(diagnosis.dana_python() is None, reason="Dana runtime not installed")
def test_dana_program_matches_python_mirror(store):
    kb = store.approved()
    incs = [fab.demo_incident()] + [fab.make_incident(s) for s in range(12)]
    feats = [readiness.assess(i["observed"])["features"] for i in incs]
    for f, d in zip(feats, diagnosis.run_dana_batch(feats, kb["rules"])):
        p = diagnosis.diagnose_py(f, kb["rules"])
        assert p["fired"] == d["fired"] and p["unknown"] == d["unknown"]
        assert all(abs(p["scores"][k] - d["scores"][k]) < 1e-9 for k in p["scores"])
