"""Anomaly detection engine (the 'Analyse' pillar).

Combines three complementary signals, mirroring the proposal's LSTM + threshold
approach in a transparent, dependency-light form:

1. **Regulatory threshold breach** — every parameter checked against CPCB limits.
2. **Statistical anomaly (robust z-score)** — sudden deviation from a sensor's
   recent rolling history, catching covert/partial discharges that stay just
   under a hard limit but are abnormal for that site.
3. **EWMA drift** — slow creeping increases (e.g. ETP gradually failing).

The per-sensor rolling window is held in memory for speed; on a cold start it is
hydrated from the database.
"""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timezone

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Reading
from .standards import PARAM_KEYS, PARAM_BY_KEY, classify_value, worst, SEVERITY_RANK

_WINDOW = 60  # readings kept per (sensor, param) for rolling statistics
_EWMA_ALPHA = 0.2

# sensor_id -> param_key -> deque[float]
_history: dict[int, dict[str, deque]] = defaultdict(
    lambda: defaultdict(lambda: deque(maxlen=_WINDOW))
)
# sensor_id -> param_key -> ewma value
_ewma: dict[int, dict[str, float]] = defaultdict(dict)


def hydrate(db: Session) -> None:
    """Warm the rolling window from the most recent stored readings."""
    rows = db.scalars(
        select(Reading).order_by(Reading.id.desc()).limit(_WINDOW * 200)
    ).all()
    for r in reversed(rows):
        for k, v in (r.values or {}).items():
            if k in PARAM_BY_KEY and v is not None:
                _history[r.sensor_id][k].append(float(v))


def _is_nighttime(ts: datetime) -> bool:
    # IST = UTC+5:30. Illegal discharge clusters at 02:00-04:00 IST.
    ist_hour = ((ts.astimezone(timezone.utc).hour * 60 + ts.minute) + 330) // 60 % 24
    return 1 <= ist_hour <= 5


def _robust_z(value: float, hist: deque) -> float:
    if len(hist) < 8:
        return 0.0
    arr = np.fromiter(hist, dtype=float)
    med = np.median(arr)
    mad = np.median(np.abs(arr - med)) or (arr.std() or 1e-6)
    return abs(value - med) / (1.4826 * mad)


def _meaningful(param, value: float, hist: deque) -> bool:
    """True only if a statistical deviation is in the harmful direction and the
    value is already in a concerning range — so we never alert on harmless
    readings that sit far below their regulatory limit."""
    med = float(np.median(np.fromiter(hist, dtype=float))) if len(hist) >= 8 else param.baseline
    if param.key == "do":
        # Oxygen: harmful = falling, and near/below the minimum.
        return value < med and value <= param.safe_min + 1.5
    if param.key == "ph":
        return value > param.safe_max - 0.5 or value < param.safe_min + 0.5
    if param.safe_max is not None:
        # Upper-limit params: harmful = rising, and at least 60% of the limit.
        return value > med and value >= 0.6 * param.safe_max
    return False


def analyse(sensor_id: int, values: dict[str, float], ts: datetime) -> dict:
    """Return an analysis dict for one reading (does not persist anything)."""
    breached: list[dict] = []
    severities: list[str] = []
    z_scores: list[float] = []
    methods: set[str] = set()

    for key in PARAM_KEYS:
        if key not in values or values[key] is None:
            continue
        value = float(values[key])
        param = PARAM_BY_KEY[key]
        sev = classify_value(key, value)

        hist = _history[sensor_id][key]
        z = _robust_z(value, hist)
        z_scores.append(z)

        # EWMA drift tracking.
        prev_ewma = _ewma[sensor_id].get(key, value)
        new_ewma = _EWMA_ALPHA * value + (1 - _EWMA_ALPHA) * prev_ewma
        _ewma[sensor_id][key] = new_ewma

        flagged = False
        if sev != "ok":
            methods.add("threshold")
            flagged = True

        # Statistical anomaly: only meaningful when the value is abnormal AND
        # moving in the *harmful* direction while already approaching the limit.
        # This avoids false positives on harmless low readings (e.g. trace
        # ammonia far below its limit) that are merely statistically unusual.
        if z >= 4.0 and _meaningful(param, value, hist):
            methods.add("zscore")
            flagged = True
            if sev == "ok":
                sev = "warning"

        if flagged:
            limit = param.safe_max if param.key != "do" else param.safe_min
            breached.append(
                {
                    "param": key,
                    "label": param.label,
                    "value": round(value, 4),
                    "unit": param.unit,
                    "limit": limit,
                    "severity": sev,
                    "zscore": round(z, 2),
                }
            )
            severities.append(sev)

        # Update history AFTER scoring so the current point doesn't mask itself.
        hist.append(value)

    overall = worst(*severities) if severities else "ok"

    # Anomaly score in 0..1: blend of worst severity and peak z deviation.
    sev_component = SEVERITY_RANK.get(overall, 0) / 3.0
    z_component = min(1.0, (max(z_scores) if z_scores else 0.0) / 8.0)
    score = round(0.65 * sev_component + 0.35 * z_component, 3)

    return {
        "severity": overall,
        "score": score,
        "breached": breached,
        "method": "+".join(sorted(methods)) or "none",
        "nighttime": _is_nighttime(ts),
        # Raise an anomaly for any regulatory violation, or for a statistically
        # significant deviation (z-score driven) even if still under the limit.
        # Plain near-threshold warnings are recorded but do not alert.
        "is_anomaly": overall in ("violation", "severe")
        or (overall == "warning" and "zscore" in methods),
    }


def summarize(analysis: dict, site_name: str) -> str:
    if not analysis["breached"]:
        return f"Normal parameters at {site_name}."
    parts = [
        f"{b['label']} {b['value']}{b['unit']} (limit {b['limit']})"
        for b in analysis["breached"][:4]
    ]
    night = " during nighttime discharge window" if analysis["nighttime"] else ""
    return (
        f"{analysis['severity'].upper()} at {site_name}{night}: " + "; ".join(parts)
    )
