"""OCEMS cross-verification — the platform's headline differentiator.

Maharashtra already mandates Online Continuous Effluent Monitoring Systems
(OCEMS) for 17 categories of highly polluting industries, but the stream is
*industry-owned, at-source*, and — per CPCB's own record — routinely suffers
data-gaps and deliberate disconnection ("switching off the PC"). SaveNadi ingests
that self-reported stream only to **cross-check it** against its own independent
ambient/outfall sensors and render a verdict:

  - ``corroborated``  : OCEMS also reports the violation  → consistent
  - ``divergent``     : OCEMS reports clean while we detect a violation → under-reporting / tampering
  - ``data_gap``      : OCEMS silent during the event → disconnection / outage
  - ``not_applicable``: unit not under OCEMS mandate / no co-located OCEMS

This is the capability that *catches OCEMS being switched off* — exactly the
documented failure mode the existing regime cannot police itself.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Industry, OcemsReading
from .standards import PARAM_KEYS, SEVERITY_RANK, classify_value, worst

# OCEMS is considered "in a data gap" if no reading within this window.
GAP_AFTER = timedelta(minutes=2)


def classify_reading(values: dict) -> str:
    sev = "ok"
    for k in PARAM_KEYS:
        if k in values and values[k] is not None:
            sev = worst(sev, classify_value(k, float(values[k])))
    return sev


def record_reading(db: Session, industry_id: int, values: dict,
                   ts: datetime | None = None) -> OcemsReading:
    sev = classify_reading(values)
    row = OcemsReading(industry_id=industry_id, ts=ts or datetime.now(timezone.utc),
                       values=values, reported_severity=sev)
    db.add(row)
    db.flush()
    return row


def verify(db: Session, *, industry: Industry | None, ambient_severity: str,
           at: datetime) -> dict:
    """Cross-check an ambient violation against the suspect unit's OCEMS feed."""
    if industry is None:
        return {"verdict": "not_applicable", "reason": "No attributed unit."}
    if not industry.ocems_mandated:
        return {"verdict": "not_applicable",
                "reason": f"{industry.name} is not under the OCEMS mandate."}

    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    latest = db.scalar(
        select(OcemsReading)
        .where(OcemsReading.industry_id == industry.id)
        .order_by(OcemsReading.id.desc()).limit(1)
    )

    if latest is None:
        return {"verdict": "data_gap", "industry": industry.name,
                "reason": "No OCEMS data ever received from this unit.",
                "ambient_severity": ambient_severity, "ocems_severity": None}

    lts = latest.ts if latest.ts.tzinfo else latest.ts.replace(tzinfo=timezone.utc)
    age = at - lts
    if age > GAP_AFTER:
        return {"verdict": "data_gap", "industry": industry.name,
                "reason": (f"OCEMS silent for {int(age.total_seconds())}s during the event "
                           f"(last report {lts.isoformat()}) — possible disconnection."),
                "ambient_severity": ambient_severity,
                "ocems_severity": latest.reported_severity,
                "ocems_last_ts": lts.isoformat()}

    # OCEMS is live — does it agree?
    if SEVERITY_RANK.get(latest.reported_severity, 0) < SEVERITY_RANK.get(ambient_severity, 0):
        return {"verdict": "divergent", "industry": industry.name,
                "reason": (f"OCEMS self-reports '{latest.reported_severity}' while independent "
                           f"sensors detect '{ambient_severity}' — suspected under-reporting."),
                "ambient_severity": ambient_severity,
                "ocems_severity": latest.reported_severity,
                "ocems_last_ts": lts.isoformat(),
                "ocems_values": latest.values}

    return {"verdict": "corroborated", "industry": industry.name,
            "reason": "OCEMS independently reports a comparable violation.",
            "ambient_severity": ambient_severity,
            "ocems_severity": latest.reported_severity,
            "ocems_last_ts": lts.isoformat()}


def status(db: Session) -> dict:
    """Per-unit OCEMS connectivity snapshot for the dashboard."""
    now = datetime.now(timezone.utc)
    out = []
    counts = {"online": 0, "data_gap": 0, "divergent": 0, "no_data": 0}
    for ind in db.scalars(select(Industry).where(Industry.ocems_mandated == True)).all():  # noqa: E712
        latest = db.scalar(select(OcemsReading)
                           .where(OcemsReading.industry_id == ind.id)
                           .order_by(OcemsReading.id.desc()).limit(1))
        if latest is None:
            st = "no_data"; last = None; sev = None
        else:
            lts = latest.ts if latest.ts.tzinfo else latest.ts.replace(tzinfo=timezone.utc)
            last = lts.isoformat(); sev = latest.reported_severity
            st = "online" if (now - lts) <= GAP_AFTER else "data_gap"
        counts[st] = counts.get(st, 0) + 1
        out.append({"industry": ind.name, "sector": ind.sector,
                    "midc_zone": ind.midc_zone, "status": st,
                    "reported_severity": sev, "last_ts": last})
    out.sort(key=lambda r: (r["status"] == "online", r["industry"]))
    return {"counts": counts, "units": out, "generated_at": now.isoformat()}
