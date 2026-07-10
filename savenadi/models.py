"""ORM models for the SaveNadi platform."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Site(Base):
    """A monitored location: an industrial outfall, river buoy, lake or coastal point."""

    __tablename__ = "sites"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    zone: Mapped[str] = mapped_column(String(80))           # e.g. "MMR", "Nashik & Godavari"
    priority: Mapped[str] = mapped_column(String(16))       # CRITICAL/HIGH/MEDIUM
    water_body: Mapped[str] = mapped_column(String(120))    # Ulhas River, Thane Creek...
    site_type: Mapped[str] = mapped_column(String(40))      # outfall/buoy/lake/coastal
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    # For river corridors: ordering so we can pair upstream/downstream buoys.
    corridor: Mapped[str | None] = mapped_column(String(80), nullable=True)
    corridor_order: Mapped[int | None] = mapped_column(Integer, nullable=True)

    sensors: Mapped[list["Sensor"]] = relationship(back_populates="site")


class Sensor(Base):
    __tablename__ = "sensors"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))           # multiparam/buoy/drone
    status: Mapped[str] = mapped_column(String(16), default="online")
    installed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    site: Mapped[Site] = relationship(back_populates="sensors")


class Device(Base):
    """A physical field node / gateway (ESP32 buoy, outfall probe stack, drone link).

    Each device authenticates with a provisioning key, publishes telemetry for one
    or more sensors at a site, and emits periodic heartbeats. This is the registry
    backing the proposal's IoT layer (LoRaWAN / 4G / NB-IoT / satellite uplinks).
    """

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(String(48), unique=True, index=True)  # SND-...
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    label: Mapped[str] = mapped_column(String(120))
    hardware: Mapped[str] = mapped_column(String(60), default="ESP32-MultiParam")
    firmware: Mapped[str] = mapped_column(String(24), default="1.0.0")
    uplink: Mapped[str] = mapped_column(String(20), default="4G")   # LoRaWAN/4G/NB-IoT/Satellite
    key_hash: Mapped[str] = mapped_column(String(255))              # PBKDF2 of device key
    status: Mapped[str] = mapped_column(String(16), default="provisioned")  # online/offline
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_rssi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_battery: Mapped[float | None] = mapped_column(Float, nullable=True)
    msg_count: Mapped[int] = mapped_column(Integer, default=0)
    provisioned_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Industry(Base):
    """Known industrial unit with a characteristic effluent chemical fingerprint."""

    __tablename__ = "industries"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    sector: Mapped[str] = mapped_column(String(60))         # textile/pharma/chemical/...
    midc_zone: Mapped[str] = mapped_column(String(80))
    water_body: Mapped[str] = mapped_column(String(120))
    consent_no: Mapped[str | None] = mapped_column(String(60), nullable=True)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    # Characteristic per-parameter signature (offset above clean baseline).
    fingerprint: Mapped[dict] = mapped_column(JSON)
    # Per-parameter consented discharge limits from the unit's Consent to Operate
    # (CTO). Anomalies are judged against these where present, else CPCB norms.
    consent_limits: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Whether this unit falls under the CPCB OCEMS mandate (17 categories).
    ocems_mandated: Mapped[bool] = mapped_column(Boolean, default=True)


class OcemsReading(Base):
    """Industry self-reported OCEMS reading (at-source, industry-owned).

    Models the existing CPCB-mandated Online Continuous Effluent Monitoring
    System stream. SaveNadi ingests it purely to *cross-check* against its own
    independent ambient/outfall sensors — detecting under-reporting (divergence)
    and the deliberate-disconnection data-gaps documented in OCEMS practice.
    """

    __tablename__ = "ocems_readings"

    id: Mapped[int] = mapped_column(primary_key=True)
    industry_id: Mapped[int] = mapped_column(ForeignKey("industries.id"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    values: Mapped[dict] = mapped_column(JSON)
    reported_severity: Mapped[str] = mapped_column(String(16), default="ok")


class Reading(Base):
    __tablename__ = "readings"

    id: Mapped[int] = mapped_column(primary_key=True)
    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensors.id"), index=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    values: Mapped[dict] = mapped_column(JSON)              # {param_key: value}
    severity: Mapped[str] = mapped_column(String(16), default="ok")

    __table_args__ = (Index("ix_readings_site_ts", "site_id", "ts"),)


class Anomaly(Base):
    __tablename__ = "anomalies"

    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensors.id"), index=True)
    reading_id: Mapped[int] = mapped_column(ForeignKey("readings.id"))
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    severity: Mapped[str] = mapped_column(String(16))
    score: Mapped[float] = mapped_column(Float)             # anomaly score 0..1
    method: Mapped[str] = mapped_column(String(40))         # threshold/zscore/ewma/combined
    breached: Mapped[dict] = mapped_column(JSON)            # [{param,value,limit,severity}]
    summary: Mapped[str] = mapped_column(Text)
    nighttime: Mapped[bool] = mapped_column(Boolean, default=False)


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    anomaly_id: Mapped[int] = mapped_column(ForeignKey("anomalies.id"), index=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    severity: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20), default="open")  # open/ack/resolved
    routed_to: Mapped[str] = mapped_column(String(120))    # MPCB,CPCB,Municipal
    actions: Mapped[dict] = mapped_column(JSON)            # automated response log
    suspect_industry_id: Mapped[int | None] = mapped_column(
        ForeignKey("industries.id"), nullable=True
    )
    suspect_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_forecast: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # OCEMS cross-check: corroborated / divergent / data_gap / not_applicable
    ocems_verdict: Mapped[str | None] = mapped_column(String(24), nullable=True)
    ocems_detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    acked_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Evidence(Base):
    """A court-ready evidence package with an immutable hash-chained record."""

    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id"), index=True)
    ref: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # SNE-2026-000123
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    payload: Mapped[dict] = mapped_column(JSON)            # full evidence snapshot
    content_hash: Mapped[str] = mapped_column(String(64))  # sha256 of payload
    prev_hash: Mapped[str] = mapped_column(String(64))     # chain link
    pdf_path: Mapped[str | None] = mapped_column(String(255), nullable=True)


class AuditLog(Base):
    """Tamper-evident, hash-chained audit trail of every meaningful event."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(80))         # system / username
    event: Mapped[str] = mapped_column(String(60))         # ingest/anomaly/alert/...
    detail: Mapped[dict] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64))
    prev_hash: Mapped[str] = mapped_column(String(64))


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20))          # admin/mpcb/cpcb/municipal/viewer
    org: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
