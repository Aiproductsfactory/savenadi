"""Water-quality parameters and CPCB / MPCB regulatory thresholds.

Threshold values follow CPCB General Standards for Discharge of Environmental
Pollutants (Environment Protection Rules, Schedule VI) for inland surface water,
and CPCB primary water-quality criteria. They are encoded here as the reference
limits the detection engine evaluates every reading against.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Parameter:
    key: str
    label: str
    unit: str
    # Acceptable operating band for inland surface water / discharge.
    safe_min: float | None
    safe_max: float | None
    # Beyond this we treat the breach as severe (court-grade violation).
    severe_max: float | None
    # Higher weight => more important in chemical-fingerprint attribution.
    fingerprint_weight: float
    # Typical baseline value used by the simulator for clean water.
    baseline: float
    # Plausible natural noise std-dev for the simulator.
    noise: float


# Order matters: this is also the canonical reading vector order used by the
# fingerprinting engine.
PARAMETERS: list[Parameter] = [
    #          key            label                 unit     smin  smax  severe  fw    base  noise
    Parameter("ph",          "pH",                 "",      6.5,  8.5,  10.0,   0.6,  7.4,  0.15),
    Parameter("do",          "Dissolved Oxygen",   "mg/L",  5.0,  None, None,   0.5,  7.5,  0.4),
    Parameter("cod",         "COD",                "mg/L",  None, 250,  1000,   1.0,  40,   8),
    Parameter("bod",         "BOD",                "mg/L",  None, 30,   150,    1.0,  8,    2),
    Parameter("turbidity",   "Turbidity",          "NTU",   None, 10,   100,    0.7,  4,    1.2),
    Parameter("conductivity","Conductivity",       "uS/cm", None, 2250, 6000,   0.6,  600,  60),
    Parameter("ammonia",     "Ammoniacal N",       "mg/L",  None, 5.0,  50,     0.9,  0.6,  0.2),
    Parameter("chromium",    "Chromium (Cr)",      "mg/L",  None, 0.1,  2.0,    1.0,  0.01, 0.004),
    Parameter("arsenic",     "Arsenic (As)",       "mg/L",  None, 0.2,  1.0,    1.0,  0.005,0.002),
    Parameter("mercury",     "Mercury (Hg)",       "mg/L",  None, 0.01, 0.1,    1.0,  0.001,0.0005),
    Parameter("lead",        "Lead (Pb)",          "mg/L",  None, 0.1,  1.0,    0.9,  0.01, 0.004),
    Parameter("temperature", "Temperature",        "degC",  None, 40,   60,     0.3,  27,   1.0),
]

PARAM_BY_KEY: dict[str, Parameter] = {p.key: p for p in PARAMETERS}
PARAM_KEYS: list[str] = [p.key for p in PARAMETERS]


def classify_value(key: str, value: float) -> str:
    """Return 'ok' | 'warning' | 'violation' | 'severe' for a single reading."""
    p = PARAM_BY_KEY.get(key)
    if p is None or value is None:
        return "ok"

    # DO is the inverse case: lower is worse.
    if p.key == "do":
        if value < 2.0:
            return "severe"
        if value < p.safe_min:
            return "violation"
        if value < p.safe_min + 1.0:
            return "warning"
        return "ok"

    # pH is a centered band: both too-acidic and too-alkaline are violations.
    if p.key == "ph":
        if (p.severe_max is not None and value >= p.severe_max) or value <= p.safe_min - 1.5:
            return "severe"
        if value > p.safe_max or value < p.safe_min:
            return "violation"
        if value > p.safe_max - 0.3 or value < p.safe_min + 0.3:
            return "warning"
        return "ok"

    # All remaining parameters are one-sided upper limits.
    if p.safe_max is not None:
        if p.severe_max is not None and value >= p.severe_max:
            return "severe"
        if value > p.safe_max:
            return "violation"
        if value > p.safe_max * 0.85:
            return "warning"

    return "ok"


SEVERITY_RANK = {"ok": 0, "warning": 1, "violation": 2, "severe": 3}


def worst(*severities: str) -> str:
    return max(severities, key=lambda s: SEVERITY_RANK.get(s, 0), default="ok")
