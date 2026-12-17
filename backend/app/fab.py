"""Synthetic semiconductor fab: Fab 01 · Line 03 · plasma etch chamber ETCH-07.

This module is the GROUND TRUTH. It knows the hidden state of the chamber (how much the temperature
controller has drifted, how worn the RF generator is, ...). Nothing else in the app reads the hidden
state: Dana and ACM only see the sensor readings, the wafer map and the lot yields it produces.
Every number here is synthetic and seeded, so every incident is reproducible.
"""
from __future__ import annotations

import math
import random
from statistics import mean

# ---- line economics (synthetic demonstration values) -------------------------------------------
HORIZON_H = 8.0          # decision horizon: one shift
WAFERS_PER_H = 25.0
TARGET_YIELD = 98.0
SCRAP_USD = 750.0        # value lost per scrapped wafer
LOST_MARGIN_USD = 150.0  # margin lost per wafer not produced during downtime
STEP_H = 1 / 6           # 10-minute simulation steps

CAUSES = ["calibration_drift", "rf_degradation", "chamber_contamination", "mfc_fault", "incoming_material"]
HIDDEN_KEYS = ["drift_c", "rf_loss", "particles", "mfc_err", "material"]
GROWTH_PER_H = {"drift_c": 0.05, "particles": 0.01}

# True effect of each action on the hidden state (multiplier, or absolute when "set").
# ACM does NOT read this table: it uses the expert consequence models from the knowledge base.
TRUE_EFFECTS: dict[str, dict[str, float]] = {
    "continue": {},
    "recalibrate_temp": {"drift_c": 0.10},
    "chamber_clean": {"particles": 0.10},
    "recalibrate_mfc": {"mfc_err": 0.10},
    "replace_rf": {"rf_loss": 0.0},
    "quarantine_lot": {"material": 0.0},
    "full_maintenance": {"drift_c": 0.0, "particles": 0.05, "rf_loss": 0.30, "mfc_err": 0.10},
    "raise_setpoint": {"drift_c": 0.45},
}


def yield_of(s: dict) -> float:
    """Die yield (%) of the chamber in hidden state s."""
    loss = (4.0 * abs(s["drift_c"]) + 30 * s["rf_loss"] + 25 * s["particles"]
            + 2.5 * abs(s["mfc_err"]) + 7.5 * s["material"])  # material: one bad lot of four
    return max(40.0, TARGET_YIELD - loss)


def grown(s: dict, hours: float) -> dict:
    out = dict(s)
    for k, rate in GROWTH_PER_H.items():
        sign = -1 if out[k] < 0 else 1
        out[k] = out[k] + sign * rate * hours
    return out


def apply_effects(s: dict, effects: dict[str, float]) -> dict:
    out = dict(s)
    for k, mult in effects.items():
        out[k] = out[k] * mult
    return out


def economics(avg_yield: float, downtime_min: float, action_cost: float) -> dict:
    down_h = min(downtime_min / 60, HORIZON_H)
    wafers = WAFERS_PER_H * (HORIZON_H - down_h)
    scrap = max(0.0, TARGET_YIELD - avg_yield) / 100 * wafers * SCRAP_USD
    lost = WAFERS_PER_H * down_h * LOST_MARGIN_USD
    return {"yield": round(avg_yield, 1), "downtime_min": downtime_min, "wafers": round(wafers),
            "scrap_loss": round(scrap), "downtime_loss": round(lost), "action_cost": round(action_cost),
            "total_loss": round(scrap + lost + action_cost)}


def horizon_yield(state_after: dict, downtime_min: float) -> float:
    """Average yield over the production part of the shift, starting after the downtime."""
    down_h = downtime_min / 60
    n = max(1, round((HORIZON_H - down_h) / STEP_H))
    return mean(yield_of(grown(state_after, down_h + i * STEP_H)) for i in range(n))


def true_outcome(hidden: dict, action_id: str, downtime_min: float, cost: float, seed: int | None = None) -> dict:
    """What really happens over the shift when action_id is executed (the 'actual' result)."""
    after = apply_effects(hidden, TRUE_EFFECTS[action_id])
    y = horizon_yield(after, downtime_min)
    if seed is not None:
        y += random.Random(seed * 7919 + len(action_id)).gauss(0, 0.5)
    return economics(y, downtime_min, cost)


# ---- incident generator ------------------------------------------------------------------------
def make_hidden(rng: random.Random, cause: str, severity: float) -> dict:
    s = {"drift_c": rng.uniform(-0.1, 0.1), "rf_loss": rng.uniform(0, 0.005), "particles": rng.uniform(0, 0.005),
         "mfc_err": rng.uniform(-0.1, 0.1), "material": 0.0}
    if cause == "calibration_drift":
        s["drift_c"] = 1.2 + 2.7 * severity
    elif cause == "rf_degradation":
        s["rf_loss"] = 0.10 + 0.30 * severity
    elif cause == "chamber_contamination":
        s["particles"] = 0.15 + 0.40 * severity
    elif cause == "mfc_fault":
        s["mfc_err"] = (2.0 + 4.0 * severity) * rng.choice([-1, 1])
    elif cause == "incoming_material":
        s["material"] = 0.5 + 0.8 * severity
    return s


SENSORS = {
    # id: (label, source, unit, period in samples)
    "TC1_probe": ("Chamber temperature · independent probe", "FDC system", "°C", 1),
    "TC2_controller": ("Chamber temperature · controller thermocouple", "Tool log", "°C", 1),
    "RF_reflected": ("RF reflected power", "Tool log", "W", 1),
    "Pressure": ("Chamber pressure", "Tool log", "mTorr", 1),
    "Gas_flow": ("CF4 flow · MFC readback", "Tool log", "sccm", 1),
    "Flow_verify": ("CF4 flow · rate-of-rise check", "FDC system", "sccm", 6),
    "Particle_count": ("Particles per wafer · inline inspection", "Metrology", "count", 8),
}
N_SAMPLES = 48  # 8 h history, one sample per 10 min


def make_sensors(rng: random.Random, h: dict, issues: list[dict]) -> dict:
    series: dict[str, list[float | None]] = {}
    for i in range(N_SAMPLES):
        ramp = min(1.0, max(0.0, (i - 12) / 30))  # the fault develops during the shift
        vals = {
            "TC1_probe": 60 + h["drift_c"] * ramp + rng.gauss(0, 0.15),
            "TC2_controller": 60 + rng.gauss(0, 0.05),  # the controller believes it holds the setpoint
            "RF_reflected": 15 + 120 * h["rf_loss"] * ramp + rng.gauss(0, 1.2),
            "Pressure": 30 + rng.gauss(0, 0.3),
            "Gas_flow": 100 + rng.gauss(0, 0.2),
            "Flow_verify": 100 * (1 + h["mfc_err"] * ramp / 100) + rng.gauss(0, 0.3),
            "Particle_count": 5 + 200 * h["particles"] * ramp + abs(rng.gauss(0, 3)),
        }
        for sid, v in vals.items():
            period = SENSORS[sid][3]
            series.setdefault(sid, []).append(round(v, 2) if i % period == 0 else None)
    for iss in issues:  # data-quality problems injected on purpose
        s = series[iss["sensor"]]
        idx = [i for i, v in enumerate(s) if v is not None]
        if not idx:
            continue
        if iss["type"] == "missing":
            for i in rng.sample(idx, min(len(idx), max(1, round(len(idx) * iss.get("frac", 0.2))))):
                s[i] = None
        elif iss["type"] == "source_down":
            for i in idx:
                s[i] = None
        elif iss["type"] == "flatline":
            first = s[idx[len(idx) // 3]]
            for i in idx[len(idx) // 3:]:
                s[i] = first
        elif iss["type"] == "spike":
            for i in rng.sample(idx, min(2, len(idx))):
                s[i] = round((s[i] or 0) * 4 + 50, 2)
    return series


def make_wafer_map(rng: random.Random, h: dict, n: int = 17) -> list[dict]:
    c = (n - 1) / 2
    clusters = [(rng.uniform(-0.6, 0.6), rng.uniform(-0.6, 0.6)) for _ in range(3)]
    cells = []
    for y in range(n):
        for x in range(n):
            dx, dy = (x - c) / c, (y - c) / c
            r = math.hypot(dx, dy)
            if r > 1.0:
                continue
            p = 0.01
            p += 0.85 * max(0.0, (r - 0.55) / 0.45) ** 1.5 * min(1.0, abs(h["drift_c"]) / 4)
            p += 0.55 * h["rf_loss"]
            near = min(math.hypot(dx - a, dy - b) for a, b in clusters)
            p += h["particles"] * (0.25 + 1.6 * math.exp(-(near / 0.22) ** 2))
            p += 0.9 * max(0.0, 1 - r / 0.6) ** 2 * min(1.0, abs(h["mfc_err"]) / 6)
            p += 0.08 * h["material"]
            cells.append({"x": x, "y": y, "defect": rng.random() < min(0.95, p)})
    return cells


def make_lots(rng: random.Random, h: dict, now_yield: float) -> list[dict]:
    lots = []
    bad = rng.randrange(4)
    for i in range(4):
        y = now_yield + rng.gauss(0, 0.6)
        if h["material"] > 0:  # incoming-material problems hit one supplier lot, not the chamber
            y = TARGET_YIELD - 0.5 + rng.gauss(0, 0.5) if i != bad else TARGET_YIELD - 30 * h["material"]
        lots.append({"lot": f"L{3100 + i}", "wafers": 25, "yield": round(min(99.5, y), 1)})
    return lots


DEMO_ISSUES = [{"type": "missing", "sensor": "TC2_controller", "frac": 0.4},
               {"type": "missing", "sensor": "Pressure", "frac": 0.1}]


def make_incident(seed: int, cause: str | None = None, severity: float | None = None,
                  issues: list[dict] | None = None) -> dict:
    """A reproducible incident: hidden truth + everything the plant can observe."""
    rng = random.Random(seed)
    cause = cause or rng.choice(CAUSES)
    severity = rng.uniform(0.15, 1.0) if severity is None else severity
    if issues is None:
        pool = [{"type": "missing", "sensor": "TC1_probe", "frac": 0.35},
                {"type": "missing", "sensor": "TC2_controller", "frac": 0.3},
                {"type": "flatline", "sensor": "RF_reflected"},
                {"type": "spike", "sensor": "Pressure"},
                {"type": "missing", "sensor": "Particle_count", "frac": 0.5},
                {"type": "source_down", "sensor": "Flow_verify"},
                {"type": "source_down", "sensor": "TC1_probe"}]
        issues = rng.sample(pool, rng.choice([0, 1, 1, 2]))
    hidden = make_hidden(rng, cause, severity)
    now = yield_of(hidden)
    return {
        "id": f"INC-{seed:04d}", "seed": seed, "fab": "Fab 01", "line": "Line 03", "tool": "ETCH-07",
        "truth": {"cause": cause, "severity": round(severity, 2), "hidden": hidden},
        "observed": {
            "yield_now": round(now + rng.gauss(0, 0.4), 1),
            "sensors": make_sensors(rng, hidden, issues),
            "wafer_map": make_wafer_map(rng, hidden),
            "lots": make_lots(rng, hidden, now),
            "injected_issues": issues,
        },
    }


def demo_incident() -> dict:
    """The incident of the live demo: calibration drift, yield ~82 %, a temperature sensor with
    missing readings and two temperature sources that disagree."""
    return make_incident(seed=301, cause="calibration_drift", severity=0.98, issues=DEMO_ISSUES) | {"id": "INC-DEMO"}
