"""Historical analytics & aggregate queries for dashboards and MPR reporting."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Alert, Anomaly, Evidence, Reading, Site


def overview(db: Session) -> dict:
    now = datetime.now(timezone.utc)
    day_ago = now - timedelta(hours=24)

    total_sites = db.scalar(select(func.count(Site.id))) or 0
    total_readings = db.scalar(select(func.count(Reading.id))) or 0
    readings_24h = db.scalar(
        select(func.count(Reading.id)).where(Reading.ts >= day_ago)
    ) or 0
    open_alerts = db.scalar(
        select(func.count(Alert.id)).where(Alert.status == "open")
    ) or 0
    anomalies_24h = db.scalar(
        select(func.count(Anomaly.id)).where(Anomaly.ts >= day_ago)
    ) or 0
    severe_24h = db.scalar(
        select(func.count(Anomaly.id)).where(
            Anomaly.ts >= day_ago, Anomaly.severity == "severe"
        )
    ) or 0
    evidence_total = db.scalar(select(func.count(Evidence.id))) or 0

    by_priority = dict(
        db.execute(
            select(Site.priority, func.count(Site.id)).group_by(Site.priority)
        ).all()
    )

    return {
        "sites": total_sites,
        "readings_total": total_readings,
        "readings_24h": readings_24h,
        "open_alerts": open_alerts,
        "anomalies_24h": anomalies_24h,
        "severe_24h": severe_24h,
        "evidence_packages": evidence_total,
        "sites_by_priority": by_priority,
        "generated_at": now.isoformat(),
    }


def site_status(db: Session) -> list[dict]:
    """Latest severity per site for the live map."""
    out = []
    sites = db.scalars(select(Site)).all()
    for s in sites:
        latest = db.scalar(
            select(Reading)
            .where(Reading.site_id == s.id)
            .order_by(Reading.id.desc())
            .limit(1)
        )
        open_alerts = db.scalar(
            select(func.count(Alert.id)).where(
                Alert.site_id == s.id, Alert.status == "open"
            )
        ) or 0
        out.append({
            "id": s.id, "code": s.code, "name": s.name, "zone": s.zone,
            "priority": s.priority, "water_body": s.water_body,
            "site_type": s.site_type, "lat": s.lat, "lon": s.lon,
            "severity": latest.severity if latest else "unknown",
            "last_ts": latest.ts.isoformat() if latest else None,
            "last_values": latest.values if latest else None,
            "open_alerts": open_alerts,
        })
    return out


def site_timeseries(db: Session, site_id: int, param: str, hours: int = 6) -> dict:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = db.scalars(
        select(Reading)
        .where(Reading.site_id == site_id, Reading.ts >= since)
        .order_by(Reading.ts.asc())
    ).all()
    points = [
        {"ts": r.ts.isoformat(), "value": (r.values or {}).get(param)}
        for r in rows
        if (r.values or {}).get(param) is not None
    ]
    return {"site_id": site_id, "param": param, "points": points}


def trend_anomalies(db: Session, days: int = 7) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = db.execute(
        select(
            func.strftime("%Y-%m-%d %H:00", Anomaly.ts).label("hour"),
            Anomaly.severity,
            func.count(Anomaly.id),
        )
        .where(Anomaly.ts >= since)
        .group_by("hour", Anomaly.severity)
        .order_by("hour")
    ).all()
    return [{"hour": h, "severity": s, "count": c} for h, s, c in rows]
