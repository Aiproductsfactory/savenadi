"""End-to-end ingestion pipeline: Sense -> Analyse -> Respond -> Enforce.

A single reading flows through here:
  store -> detect anomaly -> (if anomaly) attribute polluter + forecast risk
  -> plan automated response -> raise alert -> seal court-ready evidence
  -> append to audit chain -> broadcast to live dashboards.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import (
    audit, detection, evidence as evidence_mod, fingerprint, ocems, response, risk,
)
from .models import Alert, Anomaly, Industry, Reading, Sensor, Site


class IngestError(Exception):
    pass


def process_reading(
    db: Session, *, sensor_code: str, values: dict, ts: datetime | None
) -> dict:
    sensor = db.scalar(select(Sensor).where(Sensor.code == sensor_code))
    if sensor is None:
        raise IngestError(f"Unknown sensor: {sensor_code}")
    site = db.get(Site, sensor.site_id)
    ts = ts or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)

    analysis = detection.analyse(sensor.id, values, ts)

    reading = Reading(
        sensor_id=sensor.id,
        site_id=site.id,
        ts=ts,
        values=values,
        severity=analysis["severity"],
    )
    db.add(reading)
    db.flush()

    result = {
        "reading_id": reading.id,
        "site_code": site.code,
        "site_name": site.name,
        "ts": ts.isoformat(),
        "severity": analysis["severity"],
        "score": analysis["score"],
        "values": values,
        "anomaly_id": None,
        "alert_id": None,
        "evidence_ref": None,
        "attribution": None,
    }

    if not analysis["is_anomaly"]:
        db.commit()
        return result

    # ---- Anomaly path -------------------------------------------------------
    summary = detection.summarize(analysis, site.name)
    anomaly = Anomaly(
        site_id=site.id,
        sensor_id=sensor.id,
        reading_id=reading.id,
        ts=ts,
        severity=analysis["severity"],
        score=analysis["score"],
        method=analysis["method"],
        breached=analysis["breached"],
        summary=summary,
        nighttime=analysis["nighttime"],
    )
    db.add(anomaly)
    db.flush()

    audit.record(
        db, actor="system", event="anomaly_detected",
        detail={"anomaly_id": anomaly.id, "site": site.code,
                "severity": anomaly.severity, "score": anomaly.score},
    )

    attribution = fingerprint.attribute(db, site, values)
    forecast = risk.forecast(sensor.id)

    # OCEMS cross-check: does the suspect unit's own self-reported monitoring
    # corroborate, contradict (under-report), or has it gone silent (disconnected)?
    suspect = (db.get(Industry, attribution["industry_id"]) if attribution else None)
    ocems_verdict = ocems.verify(db, industry=suspect,
                                 ambient_severity=analysis["severity"], at=ts)

    plan = response.plan_response(
        analysis["severity"],
        nighttime=analysis["nighttime"],
        site_type=site.site_type,
        attribution=attribution,
    )

    alert = Alert(
        anomaly_id=anomaly.id,
        site_id=site.id,
        ts=ts,
        severity=analysis["severity"],
        routed_to=",".join(plan["routed_to"]),
        actions=plan["actions"],
        suspect_industry_id=attribution["industry_id"] if attribution else None,
        suspect_confidence=attribution["confidence"] if attribution else None,
        risk_forecast=forecast,
        ocems_verdict=ocems_verdict.get("verdict"),
        ocems_detail=ocems_verdict,
    )
    db.add(alert)
    db.flush()

    audit.record(
        db, actor="system", event="alert_raised",
        detail={"alert_id": alert.id, "routed_to": plan["routed_to"],
                "suspect": attribution["industry_name"] if attribution else None},
    )

    # Seal court-ready evidence for genuine violations (not mere warnings).
    ev = None
    if analysis["severity"] in ("violation", "severe"):
        ev = evidence_mod.build_package(db, alert)

    db.commit()

    result.update(
        anomaly_id=anomaly.id,
        alert_id=alert.id,
        evidence_ref=ev.ref if ev else None,
        attribution=attribution,
        summary=summary,
        risk_forecast=forecast,
        actions=plan["actions"],
        nighttime=analysis["nighttime"],
        breached=analysis["breached"],
        ocems=ocems_verdict,
    )
    return result
