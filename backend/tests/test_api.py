import pytest
from fastapi.testclient import TestClient

from app import diagnosis, knowledge, main


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "store", knowledge.Store(tmp_path / "kb.json"))
    monkeypatch.setattr(main, "RUNS", tmp_path / "runs.json")
    monkeypatch.setattr(diagnosis, "_dana_status", {"engine": "python-mirror", "detail": "tests"})
    main._cache.clear()
    main.state.update(incident=main.fab.demo_incident(), approval=None, executed=None)
    return TestClient(main.app)


def _opt(v, action):
    return next(o for o in v["acm"]["options"] if o["action"] == action)


def test_incident_view_hides_truth(client):
    v = client.get("/api/incident").json()
    assert v["incident"]["anomaly"] is True
    assert "truth" not in v["incident"] and "hidden" not in str(v["incident"])
    assert v["acm"]["recommended"] == "recalibrate_temp"


def test_approval_gate(client):
    v = client.get("/api/incident").json()
    assert client.post("/api/approve", json={"action": "raise_setpoint",
                                             "plan_hash": _opt(v, "raise_setpoint")["plan_hash"]}).status_code == 403
    assert client.post("/api/approve", json={"action": "recalibrate_temp", "plan_hash": "stale"}).status_code == 409
    assert client.post("/api/execute").status_code == 400
    ok = client.post("/api/approve", json={"action": "recalibrate_temp",
                                           "plan_hash": _opt(v, "recalibrate_temp")["plan_hash"]})
    assert ok.status_code == 200
    ex = client.post("/api/execute").json()["executed"]
    assert ex["verdict"] in ("MATCH", "MISMATCH") and ex["true_cause"] == "calibration_drift"
    assert ex["learned"]["n"] == 1
    assert client.post("/api/execute").status_code == 409  # execute once
    assert len(client.get("/api/runs").json()) == 1


def test_three_questions(client):
    for q, kind in [("Why did yield drop?", "root cause"), ("Can we trust the diagnosis with missing data?", "data quality"),
                    ("What happens if we continue production?", "consequences")]:
        r = client.post("/api/ask", json={"q": q}).json()
        assert r["kind"] == kind and r["answer"]


def test_studio_flow_and_evaluation(client):
    r = client.post("/api/studio/extract", json={"answers": knowledge.SAMPLE_INTERVIEW}).json()
    assert r["drafts"] and not r["unparsed"]
    d = next(x["item"] for x in r["drafts"] if x["kind"] == "rules")
    assert client.post("/api/studio/decide", json={"kind": "rules", "id": d["id"], "decision": "approve"}).status_code == 200
    ev = client.get("/api/evaluation?n=20").json()
    assert set(ev["kpis"]) == {"generic", "dana", "dana_acm"}


def test_new_incident(client):
    v = client.post("/api/incident", json={"seed": 42, "cause": "mfc_fault"}).json()
    assert v["incident"]["id"] == "INC-0042"
    assert client.post("/api/incident", json={"cause": "nope"}).status_code == 400
