"""Predictive risk engine — the 6-24h forecast referenced in the proposal.

Lightweight, explainable forecasting: per critical parameter we fit a linear
trend over the recent rolling window and project it forward, then translate the
projected breach time into a downstream risk level. This stands in for the LSTM
risk model while remaining fully transparent and dependency-light.
"""
from __future__ import annotations

import numpy as np

from .detection import _history
from .standards import PARAM_BY_KEY

_HORIZONS_H = (6, 12, 24)
# Assume ~1 reading / 30s from the simulator => readings per hour.
_READINGS_PER_HOUR = 120


def _project(hist, horizon_readings: int) -> float | None:
    if len(hist) < 10:
        return None
    y = np.fromiter(hist, dtype=float)
    x = np.arange(len(y))
    # Robust-ish linear fit on the last portion of the window.
    n = min(len(y), 40)
    slope, intercept = np.polyfit(x[-n:], y[-n:], 1)
    return float(intercept + slope * (len(y) - 1 + horizon_readings))


def forecast(sensor_id: int) -> dict:
    """Project critical parameters forward and grade downstream risk."""
    projections = {}
    risk_score = 0.0
    rising = []

    for key in ("cod", "bod", "ammonia", "chromium", "arsenic", "mercury", "lead", "do"):
        hist = _history.get(sensor_id, {}).get(key)
        if not hist or len(hist) < 10:
            continue
        param = PARAM_BY_KEY[key]
        per_h = {}
        for h in _HORIZONS_H:
            proj = _project(hist, h * _READINGS_PER_HOUR)
            if proj is None:
                continue
            per_h[f"{h}h"] = round(proj, 4)

        if not per_h:
            continue
        proj24 = per_h.get("24h")
        limit = param.safe_min if key == "do" else param.safe_max
        if proj24 is not None and limit is not None:
            if key == "do":
                ratio = max(0.0, (limit - proj24) / max(limit, 1e-6))
            else:
                ratio = max(0.0, (proj24 - limit) / max(limit, 1e-6))
            if ratio > 0:
                rising.append(key)
            risk_score = max(risk_score, min(1.0, ratio))
        projections[key] = {"label": param.label, "unit": param.unit, "proj": per_h}

    if risk_score >= 0.66:
        level = "HIGH"
    elif risk_score >= 0.3:
        level = "ELEVATED"
    elif rising:
        level = "WATCH"
    else:
        level = "LOW"

    return {
        "risk_level": level,
        "risk_score": round(risk_score, 3),
        "rising_parameters": rising,
        "projections": projections,
        "horizon_hours": list(_HORIZONS_H),
    }
