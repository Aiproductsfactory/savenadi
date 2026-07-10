"""Chemical fingerprinting & polluter attribution.

When an anomaly is detected, we compute the *delta signature* — how far each
parameter has risen above the site's clean baseline — and match it against the
known effluent fingerprints of nearby industries. This is the proposal's
"identifies specific polluters from mixed effluent signatures" capability.

Matching uses cosine similarity on the weighted, normalized delta vector,
gated by geographic proximity (same water body / MIDC zone, within radius).
"""
from __future__ import annotations

import math

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Industry, Site
from .standards import PARAMETERS, PARAM_BY_KEY


def _haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _delta_vector(values: dict[str, float]) -> np.ndarray:
    """Weighted, baseline-subtracted, normalized signature of a reading."""
    vec = []
    for p in PARAMETERS:
        v = values.get(p.key)
        if v is None:
            vec.append(0.0)
            continue
        if p.key == "do":
            # Oxygen depletion is the pollution signal for DO.
            delta = max(0.0, p.baseline - v)
        elif p.key == "ph":
            delta = abs(v - p.baseline)
        else:
            delta = max(0.0, v - p.baseline)
        # Scale by a representative span so heavy metals (tiny absolute numbers)
        # and COD (large numbers) are comparable, then weight by importance.
        span = (p.severe_max or p.safe_max or p.baseline or 1.0)
        vec.append((delta / span) * p.fingerprint_weight)
    arr = np.array(vec, dtype=float)
    return arr


def _industry_vector(fingerprint: dict) -> np.ndarray:
    vec = []
    for p in PARAMETERS:
        raw = float(fingerprint.get(p.key, 0.0))
        span = (p.severe_max or p.safe_max or p.baseline or 1.0)
        vec.append((raw / span) * p.fingerprint_weight)
    return np.array(vec, dtype=float)


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def attribute(
    db: Session, site: Site, values: dict[str, float], radius_km: float = 12.0
) -> dict | None:
    """Return best-matching industry with confidence, or None."""
    sig = _delta_vector(values)
    if np.linalg.norm(sig) == 0:
        return None

    candidates = db.scalars(
        select(Industry).where(Industry.water_body == site.water_body)
    ).all()
    # Fall back to geographic radius if no water-body match.
    if not candidates:
        candidates = db.scalars(select(Industry)).all()

    scored = []
    for ind in candidates:
        dist = _haversine_km(site.lat, site.lon, ind.lat, ind.lon)
        if dist > radius_km and ind.water_body != site.water_body:
            continue
        sim = _cosine(sig, _industry_vector(ind.fingerprint))
        # Proximity factor: closer industries weighted higher.
        prox = max(0.2, 1.0 - dist / (radius_km * 2))
        confidence = round(sim * prox, 3)
        scored.append((confidence, sim, dist, ind))

    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    confidence, sim, dist, ind = scored[0]
    if confidence < 0.25:
        return None

    runner_up = scored[1][0] if len(scored) > 1 else 0.0
    # Dominant signal parameters (what drove the match).
    drivers = sorted(
        (
            {"param": p.key, "label": p.label, "value": round(values.get(p.key, 0), 4)}
            for p in PARAMETERS
            if p.key in ("chromium", "arsenic", "mercury", "lead", "cod", "ammonia", "ph")
            and values.get(p.key) is not None
        ),
        key=lambda d: 0,
    )

    return {
        "industry_id": ind.id,
        "industry_name": ind.name,
        "sector": ind.sector,
        "midc_zone": ind.midc_zone,
        "consent_no": ind.consent_no,
        "confidence": confidence,
        "similarity": round(sim, 3),
        "distance_km": round(dist, 2),
        "margin_over_next": round(confidence - runner_up, 3),
        "signature_drivers": drivers[:5],
    }
