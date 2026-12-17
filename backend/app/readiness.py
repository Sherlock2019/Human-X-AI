"""Data Readiness Agent: checks what the plant reports before anyone reasons on it.

Finds missing readings, frozen (flat-lined) sensors, spikes and sources that disagree, scores data
completeness, and turns the raw observations into features. A feature that cannot be trusted is None,
never a guess: the diagnosis then treats it as UNKNOWN.
"""
from __future__ import annotations

import math
from statistics import mean, pstdev

from .fab import N_SAMPLES, SENSORS

SPIKE_MAD = 25.0  # a reading this many median-absolute-deviations from the median is a spike (learnable)


def _present(s):
    return [v for v in s if v is not None]


def _sensor_report(sid: str, s: list, spike_mad: float = SPIKE_MAD) -> dict:
    label, source, unit, period = SENSORS[sid]
    expected = len(range(0, N_SAMPLES, period))
    vals = _present(s)
    completeness = len(vals) / expected
    issues = []
    if completeness < 1:
        issues.append(f"{expected - len(vals)} of {expected} readings missing")
    tail = vals[len(vals) // 3:]
    if len(tail) >= 6 and pstdev(tail) < 1e-9:
        issues.append("frozen value (flat-line): sensor stuck")
    if len(vals) >= 6:
        med = sorted(vals)[len(vals) // 2]
        mad = sorted(abs(v - med) for v in vals)[len(vals) // 2] or 0.05
        spikes = [v for v in vals if abs(v - med) / mad > spike_mad]
        if spikes:
            issues.append(f"{len(spikes)} implausible spike(s) ignored")
    status = "ok"
    if issues:
        status = "degraded"
    if completeness < 0.5 or any("frozen" in i for i in issues):
        status = "failed"
    return {"id": sid, "label": label, "source": source, "unit": unit, "expected": expected,
            "present": len(vals), "completeness": round(completeness, 3), "status": status, "issues": issues}


def _clean(s: list, spike_mad: float = SPIKE_MAD) -> list:
    """Drop spikes, keep the time position (None)."""
    vals = _present(s)
    if len(vals) < 6:
        return s
    med = sorted(vals)[len(vals) // 2]
    mad = sorted(abs(v - med) for v in vals)[len(vals) // 2] or 0.05
    return [None if v is None or abs(v - med) / mad > spike_mad else v for v in s]


def _recent_mean(s: list, n: int = 12, min_pts: int = 3):
    vals = _present(s[-n:])
    return mean(vals) if len(vals) >= min_pts else None


def wafer_features(cells: list[dict]) -> dict:
    xs = [c["x"] for c in cells]
    c0 = (max(xs) + min(xs)) / 2
    rate = {"inner": [0, 0], "mid": [0, 0], "edge": [0, 0]}
    grid = {(c["x"], c["y"]): c["defect"] for c in cells}
    for c in cells:
        r = math.hypot(c["x"] - c0, c["y"] - c0) / c0
        zone = "inner" if r < 0.4 else "edge" if r > 0.7 else "mid"
        rate[zone][0] += c["defect"]
        rate[zone][1] += 1
    z = {k: (a / b if b else 0) for k, (a, b) in rate.items()}
    defects = [k for k, d in grid.items() if d]
    defect_rate = len(defects) / len(cells)
    # clustering: share of defects with a defective neighbour, relative to what randomness gives
    nb = sum(any(grid.get((x + dx, y + dy)) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))) for x, y in defects)
    expected = 1 - (1 - defect_rate) ** 4
    clustering = (nb / len(defects)) / expected if defects and expected > 0 else 1.0
    eps = 0.01
    return {"defect_rate": round(defect_rate, 3), "edge_ratio": round((z["edge"] + eps) / (z["inner"] + eps), 2),
            "center_ratio": round((z["inner"] + eps) / (z["edge"] + eps), 2), "clustering": round(clustering, 2),
            "zones": {k: round(v, 3) for k, v in z.items()}}


def assess(observed: dict, spike_mad: float = SPIKE_MAD) -> dict:
    sensors = observed["sensors"]
    reports = {sid: _sensor_report(sid, s, spike_mad) for sid, s in sensors.items()}
    expected = sum(r["expected"] for r in reports.values())
    present = sum(r["present"] for r in reports.values())
    usable = {sid: (None if reports[sid]["status"] == "failed" else _clean(s, spike_mad)) for sid, s in sensors.items()}

    def m(sid, n=12, min_pts=3):
        s = usable[sid]
        return None if s is None else _recent_mean(s, n, min_pts)

    tc1, tc2 = m("TC1_probe"), m("TC2_controller")
    conflicts = []
    temp_offset = None
    if tc1 is not None and tc2 is not None:
        temp_offset = round(tc1 - tc2, 2)
        if abs(temp_offset) > 1.0:
            conflicts.append({"between": ["TC1_probe", "TC2_controller"],
                              "detail": f"Independent probe reads {tc1:.1f} °C, controller log {tc2:.1f} °C "
                                        f"(difference {temp_offset:+.1f} °C). Two sources disagree."})
    flow, verify = m("Gas_flow"), m("Flow_verify", 12, 1)
    flow_dev = None
    if flow is not None and verify is not None:
        flow_dev = round((verify - flow) / flow * 100, 2)
        if abs(flow_dev) > 1.5:
            conflicts.append({"between": ["Gas_flow", "Flow_verify"],
                              "detail": f"MFC readback {flow:.1f} sccm vs rate-of-rise check {verify:.1f} sccm "
                                        f"({flow_dev:+.1f} %)."})
    lots = observed["lots"]
    lot_y = [l["yield"] for l in lots]
    features = {
        "temp_offset": temp_offset,
        "rf_reflected": None if m("RF_reflected") is None else round(m("RF_reflected"), 1),
        "flow_dev": flow_dev,
        "particles": None if m("Particle_count", 16, 1) is None else round(m("Particle_count", 16, 1), 1),
        "lot_spread": round(max(lot_y) - min(lot_y), 1),
        **{k: v for k, v in wafer_features(observed["wafer_map"]).items() if k != "zones"},
    }
    failed = [r["label"] for r in reports.values() if r["status"] == "failed"]
    degraded = [r["label"] for r in reports.values() if r["status"] == "degraded"]
    unknown = [k for k, v in features.items() if v is None]
    trust = max(0.3, 1 - 0.12 * len(failed) - 0.04 * len(degraded) - 0.08 * len(unknown))
    return {
        "completeness": round(present / expected, 3),
        "trust": round(trust, 2),
        "sensors": list(reports.values()),
        "conflicts": conflicts,
        "features": features,
        "unknown_features": unknown,
        "summary": (f"{present} of {expected} expected readings present ({present / expected:.0%}). "
                    + (f"Unusable: {', '.join(failed)}. " if failed else "")
                    + (f"Degraded: {', '.join(degraded)}. " if degraded else "")
                    + (f"{len(conflicts)} source conflict(s)." if conflicts else "No source conflict.")),
    }
