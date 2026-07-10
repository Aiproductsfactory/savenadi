"""SaveNadi FastAPI application — API + dashboard server."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from fastapi import (
    Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import analytics, audit, devices as devices_mod, legal, ocems as ocems_mod
from .auth import create_token, get_current_user, require_roles, verify_password
from .config import settings
from .database import SessionLocal, get_db, init_db
from .detection import hydrate
from .models import (
    Alert, Anomaly, Device, Evidence, Industry, Reading, Sensor, Site, User,
)
from .pipeline import IngestError, process_reading
from .schemas import (
    AlertAck, CertificateRequest, Heartbeat, IngestResult, LoginIn, OcemsIn,
    ProvisionIn, ProvisionOut, ReadingIn, TelemetryBatch, TelemetryResult, TokenOut,
)
from .ws import hub

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


# Captured at startup so the synchronous ingestion path can schedule WS
# broadcasts onto the running event loop from a worker thread.
_loop: asyncio.AbstractEventLoop | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _loop
    _loop = asyncio.get_running_loop()
    settings.ensure_dirs()
    init_db()
    db = SessionLocal()
    try:
        hydrate(db)
    finally:
        db.close()
    yield


app = FastAPI(title="SaveNadi", version="0.1.0", lifespan=lifespan)


def _broadcast(event: dict) -> None:
    if _loop is not None:
        asyncio.run_coroutine_threadsafe(hub.broadcast(event), _loop)


# ============================================================ AUTH ============


@app.post("/api/auth/login", response_model=TokenOut)
def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[Session, Depends(get_db)],
):
    user = db.scalar(select(User).where(User.username == form.username))
    if not user or not user.active or not verify_password(form.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    token = create_token(sub=user.username, role=user.role, org=user.org)
    audit.record(db, actor=user.username, event="login", detail={"role": user.role})
    db.commit()
    return TokenOut(access_token=token, role=user.role, full_name=user.full_name, org=user.org)


@app.get("/api/auth/me")
def me(user: Annotated[User, Depends(get_current_user)]):
    return {"username": user.username, "full_name": user.full_name,
            "role": user.role, "org": user.org}


# ========================================================= INGESTION ==========


def _broadcast_result(result: dict) -> None:
    """Push a processed reading (and any alert) to live dashboards."""
    _broadcast({"type": "reading", **{k: result[k] for k in
               ("reading_id", "site_code", "site_name", "ts", "severity", "score", "values")}})
    if result.get("alert_id"):
        _broadcast({"type": "alert", "alert_id": result["alert_id"],
                    "site_name": result["site_name"], "severity": result["severity"],
                    "summary": result.get("summary"),
                    "evidence_ref": result.get("evidence_ref"),
                    "attribution": result.get("attribution"),
                    "ocems": result.get("ocems"),
                    "ts": result["ts"]})


@app.post("/api/ingest", response_model=IngestResult)
def ingest(payload: ReadingIn, db: Annotated[Session, Depends(get_db)]):
    """Simple single-reading ingestion (used by the local simulator)."""
    try:
        result = process_reading(
            db, sensor_code=payload.sensor_code, values=payload.values, ts=payload.ts
        )
    except IngestError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    _broadcast_result(result)
    return IngestResult(
        reading_id=result["reading_id"], severity=result["severity"],
        anomaly_id=result.get("anomaly_id"), alert_id=result.get("alert_id"),
        evidence_ref=result.get("evidence_ref"),
    )


# ===================================================== IoT DEVICE LAYER ========


def _auth_device(db: Session, device_id: str, x_device_key: str | None) -> Device:
    if not x_device_key:
        raise HTTPException(status_code=401, detail="Missing X-Device-Key")
    dev = devices_mod.authenticate(db, device_id, x_device_key)
    if dev is None:
        raise HTTPException(status_code=401, detail="Invalid device credentials")
    return dev


@app.post("/api/v1/telemetry", response_model=TelemetryResult)
def telemetry(
    batch: TelemetryBatch,
    db: Annotated[Session, Depends(get_db)],
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
):
    """Authenticated, batched telemetry ingestion — the production device path.

    A field node (ESP32 / gateway) authenticates with its device key and submits
    one or more sensor readings. Each reading runs the full Sense→Analyse→Respond
    →Enforce pipeline. Devices may batch to conserve power on LoRaWAN/NB-IoT.
    """
    dev = _auth_device(db, batch.device_id, x_device_key)
    if batch.fw:
        dev.firmware = batch.fw
    alerts: list[int] = []
    evidence: list[str] = []
    accepted = 0
    for sample in batch.readings:
        try:
            result = process_reading(
                db, sensor_code=sample.sensor_code, values=sample.values, ts=sample.ts
            )
        except IngestError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        accepted += 1
        _broadcast_result(result)
        if result.get("alert_id"):
            alerts.append(result["alert_id"])
        if result.get("evidence_ref"):
            evidence.append(result["evidence_ref"])
    devices_mod.touch(db, dev, rssi=batch.rssi, battery=batch.battery,
                      n_msgs=len(batch.readings))
    db.commit()
    return TelemetryResult(accepted=accepted, alerts=alerts, evidence=evidence)


@app.post("/api/v1/heartbeat")
def heartbeat(
    hb: Heartbeat,
    db: Annotated[Session, Depends(get_db)],
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
):
    dev = _auth_device(db, hb.device_id, x_device_key)
    if hb.fw:
        dev.firmware = hb.fw
    devices_mod.touch(db, dev, rssi=hb.rssi, battery=hb.battery, n_msgs=0)
    db.commit()
    return {"device_id": dev.device_id, "status": "online",
            "server_ts": datetime.now(timezone.utc).isoformat()}


@app.get("/api/fleet")
def get_fleet(db: Annotated[Session, Depends(get_db)],
              _: Annotated[User, Depends(get_current_user)]):
    return devices_mod.fleet_status(db)


# --------------------------------------------------- OCEMS cross-verification --


@app.post("/api/v1/ocems")
def ingest_ocems(payload: OcemsIn, db: Annotated[Session, Depends(get_db)]):
    """Ingest an industry's self-reported OCEMS reading (for cross-verification).

    In production this stream arrives from CPCB RTDMS / the MPCB OCEMS portal;
    here the OCEMS feed simulator posts on each unit's behalf."""
    ind = None
    if payload.industry_id is not None:
        ind = db.get(Industry, payload.industry_id)
    elif payload.industry_name:
        ind = db.scalar(select(Industry).where(Industry.name == payload.industry_name))
    if ind is None:
        raise HTTPException(404, "Unknown industry")
    row = ocems_mod.record_reading(db, ind.id, payload.values, payload.ts)
    db.commit()
    return {"industry_id": ind.id, "reported_severity": row.reported_severity}


@app.get("/api/ocems/status")
def ocems_status(db: Annotated[Session, Depends(get_db)],
                 _: Annotated[User, Depends(get_current_user)]):
    return ocems_mod.status(db)


@app.post("/api/devices/provision", response_model=ProvisionOut)
def provision_device(
    body: ProvisionIn,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(require_roles("admin"))],
):
    if not db.get(Site, body.site_id):
        raise HTTPException(404, "Site not found")
    if db.scalar(select(Device).where(Device.device_id == body.device_id)):
        raise HTTPException(409, "Device ID already provisioned")
    dev, key = devices_mod.provision(
        db, device_id=body.device_id, site_id=body.site_id, label=body.label,
        hardware=body.hardware, uplink=body.uplink, firmware=body.firmware,
    )
    audit.record(db, actor=user.username, event="device_provisioned",
                 detail={"device_id": dev.device_id, "site_id": body.site_id})
    db.commit()
    return ProvisionOut(device_id=dev.device_id, key=key, site_id=dev.site_id,
                        label=dev.label, uplink=dev.uplink)


# ========================================================== READ APIS =========


@app.get("/api/overview")
def get_overview(db: Annotated[Session, Depends(get_db)],
                 _: Annotated[User, Depends(get_current_user)]):
    return analytics.overview(db)


@app.get("/api/sites")
def get_sites(db: Annotated[Session, Depends(get_db)],
              _: Annotated[User, Depends(get_current_user)]):
    return analytics.site_status(db)


@app.get("/api/sites/{site_id}/timeseries")
def get_timeseries(site_id: int, db: Annotated[Session, Depends(get_db)],
                   _: Annotated[User, Depends(get_current_user)],
                   param: str = Query("cod"), hours: int = Query(6, ge=1, le=168)):
    return analytics.site_timeseries(db, site_id, param, hours)


@app.get("/api/sites/{site_id}")
def get_site_detail(site_id: int, db: Annotated[Session, Depends(get_db)],
                    _: Annotated[User, Depends(get_current_user)]):
    site = db.get(Site, site_id)
    if not site:
        raise HTTPException(404, "Site not found")
    sensors = db.scalars(select(Sensor).where(Sensor.site_id == site_id)).all()
    latest = db.scalar(select(Reading).where(Reading.site_id == site_id)
                       .order_by(Reading.id.desc()).limit(1))
    recent_anoms = db.scalars(select(Anomaly).where(Anomaly.site_id == site_id)
                              .order_by(Anomaly.id.desc()).limit(10)).all()
    return {
        "site": {"id": site.id, "code": site.code, "name": site.name,
                 "zone": site.zone, "priority": site.priority,
                 "water_body": site.water_body, "site_type": site.site_type,
                 "lat": site.lat, "lon": site.lon},
        "sensors": [{"code": s.code, "kind": s.kind, "status": s.status} for s in sensors],
        "latest": {"ts": latest.ts.isoformat(), "values": latest.values,
                   "severity": latest.severity} if latest else None,
        "recent_anomalies": [{"id": a.id, "ts": a.ts.isoformat(), "severity": a.severity,
                              "summary": a.summary, "score": a.score} for a in recent_anoms],
    }


@app.get("/api/anomalies")
def get_anomalies(db: Annotated[Session, Depends(get_db)],
                  _: Annotated[User, Depends(get_current_user)],
                  limit: int = Query(50, ge=1, le=500)):
    rows = db.scalars(select(Anomaly).order_by(Anomaly.id.desc()).limit(limit)).all()
    out = []
    for a in rows:
        site = db.get(Site, a.site_id)
        out.append({"id": a.id, "ts": a.ts.isoformat(), "site": site.name if site else "?",
                    "site_id": a.site_id, "severity": a.severity, "score": a.score,
                    "method": a.method, "nighttime": a.nighttime, "summary": a.summary,
                    "breached": a.breached})
    return out


@app.get("/api/alerts")
def get_alerts(db: Annotated[Session, Depends(get_db)],
               _: Annotated[User, Depends(get_current_user)],
               status_filter: str | None = Query(None, alias="status"),
               limit: int = Query(50, ge=1, le=500)):
    q = select(Alert).order_by(Alert.id.desc())
    if status_filter:
        q = q.where(Alert.status == status_filter)
    rows = db.scalars(q.limit(limit)).all()
    out = []
    for al in rows:
        site = db.get(Site, al.site_id)
        suspect = db.get(Industry, al.suspect_industry_id) if al.suspect_industry_id else None
        ev = db.scalar(select(Evidence).where(Evidence.alert_id == al.id).limit(1))
        out.append({
            "id": al.id, "ts": al.ts.isoformat(), "site": site.name if site else "?",
            "site_id": al.site_id, "severity": al.severity, "status": al.status,
            "routed_to": al.routed_to.split(","), "actions": al.actions,
            "suspect": suspect.name if suspect else None,
            "suspect_confidence": al.suspect_confidence,
            "risk_forecast": al.risk_forecast,
            "ocems_verdict": al.ocems_verdict,
            "ocems_detail": al.ocems_detail,
            "evidence_ref": ev.ref if ev else None,
            "acked_by": al.acked_by,
        })
    return out


@app.post("/api/alerts/{alert_id}/ack")
def ack_alert(alert_id: int, body: AlertAck,
              db: Annotated[Session, Depends(get_db)],
              user: Annotated[User, Depends(require_roles("mpcb", "cpcb", "municipal"))]):
    al = db.get(Alert, alert_id)
    if not al:
        raise HTTPException(404, "Alert not found")
    al.status = body.status
    al.acked_by = user.username
    if body.status == "resolved":
        al.resolved_at = datetime.now(timezone.utc)
    audit.record(db, actor=user.username, event=f"alert_{body.status}",
                 detail={"alert_id": alert_id, "note": body.note})
    db.commit()
    return {"id": al.id, "status": al.status, "acked_by": al.acked_by}


# ========================================================== EVIDENCE ==========


@app.get("/api/evidence")
def list_evidence(db: Annotated[Session, Depends(get_db)],
                  _: Annotated[User, Depends(get_current_user)],
                  limit: int = Query(50, ge=1, le=500)):
    rows = db.scalars(select(Evidence).order_by(Evidence.id.desc()).limit(limit)).all()
    out = []
    for e in rows:
        out.append({"id": e.id, "ref": e.ref, "ts": e.ts.isoformat(),
                    "alert_id": e.alert_id, "content_hash": e.content_hash,
                    "has_pdf": bool(e.pdf_path),
                    "site": e.payload.get("site", {}).get("name"),
                    "severity": e.payload.get("violation", {}).get("severity"),
                    "suspect": (e.payload.get("attribution") or {}).get("industry")})
    return out


@app.get("/api/evidence/{ref}")
def get_evidence(ref: str, db: Annotated[Session, Depends(get_db)],
                 _: Annotated[User, Depends(get_current_user)]):
    e = db.scalar(select(Evidence).where(Evidence.ref == ref))
    if not e:
        raise HTTPException(404, "Evidence not found")
    return {"ref": e.ref, "ts": e.ts.isoformat(), "content_hash": e.content_hash,
            "prev_hash": e.prev_hash, "has_pdf": bool(e.pdf_path), "payload": e.payload}


@app.get("/api/evidence/{ref}/pdf")
def get_evidence_pdf(ref: str, db: Annotated[Session, Depends(get_db)],
                     _: Annotated[User, Depends(get_current_user)]):
    e = db.scalar(select(Evidence).where(Evidence.ref == ref))
    if not e or not e.pdf_path or not Path(e.pdf_path).exists():
        raise HTTPException(404, "Evidence PDF not available")
    return FileResponse(e.pdf_path, media_type="application/pdf",
                        filename=f"{ref}.pdf")


@app.post("/api/evidence/{ref}/certificate")
def issue_certificate(
    ref: str, body: CertificateRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(require_roles("admin", "mpcb", "cpcb"))],
):
    """Issue a Section 65B / BSA 2023 §63 certificate for an evidence package,
    in the name of the issuing officer (the responsible official)."""
    ev = db.scalar(select(Evidence).where(Evidence.ref == ref))
    if not ev:
        raise HTTPException(404, "Evidence not found")
    cert = legal.build_certificate(
        ev,
        officer_name=body.officer_name or user.full_name,
        officer_role=body.officer_role or f"{user.role.upper()} Officer",
        officer_org=body.officer_org or user.org,
    )
    path = legal.render_certificate_pdf(cert)
    audit.record(db, actor=user.username, event="65b_certificate_issued",
                 detail={"evidence_ref": ref, "cert_ref": cert["ref"]})
    db.commit()
    return FileResponse(path, media_type="application/pdf", filename=f"{cert['ref']}.pdf")


@app.get("/api/audit/verify")
def verify_audit(db: Annotated[Session, Depends(get_db)],
                 _: Annotated[User, Depends(require_roles("admin", "cpcb", "mpcb"))]):
    return audit.verify_chain(db)


@app.get("/api/trends/anomalies")
def trends(db: Annotated[Session, Depends(get_db)],
           _: Annotated[User, Depends(get_current_user)],
           days: int = Query(7, ge=1, le=90)):
    return analytics.trend_anomalies(db, days)


# =================================================== MPR AUTO-REPORTING ========


def _resolve_month(month: str | None) -> tuple[int, int]:
    if month:
        try:
            y, m = month.split("-")
            return int(y), int(m)
        except (ValueError, AttributeError):
            raise HTTPException(400, "month must be YYYY-MM")
    now = datetime.now(timezone.utc)
    return now.year, now.month


@app.get("/api/reports/mpr")
def get_mpr(db: Annotated[Session, Depends(get_db)],
            _: Annotated[User, Depends(get_current_user)],
            month: str | None = Query(None, description="YYYY-MM; defaults to current")):
    from . import reports
    y, m = _resolve_month(month)
    return reports.mpr_data(db, y, m)


@app.get("/api/reports/mpr/pdf")
def get_mpr_pdf(db: Annotated[Session, Depends(get_db)],
                user: Annotated[User, Depends(require_roles("admin", "mpcb", "cpcb"))],
                month: str | None = Query(None)):
    from . import reports
    y, m = _resolve_month(month)
    data = reports.mpr_data(db, y, m)
    path = reports.render_mpr_pdf(data)
    audit.record(db, actor=user.username, event="mpr_generated",
                 detail={"period": data["period"]})
    db.commit()
    fname = f"MPR_{data['period'].replace(' ', '_')}.pdf"
    return FileResponse(path, media_type="application/pdf", filename=fname)


# ============================================================ WS ==============


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    await hub.connect(ws)
    try:
        while True:
            await ws.receive_text()  # keepalive / ignore client messages
    except WebSocketDisconnect:
        await hub.disconnect(ws)
    except Exception:
        await hub.disconnect(ws)


# ====================================================== STATIC / UI ===========


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/healthz")
def healthz():
    return {"status": "ok", "service": "savenadi", "ts": datetime.now(timezone.utc).isoformat()}


if WEB_DIR.exists():
    app.mount("/web", StaticFiles(directory=WEB_DIR, html=True), name="web")
