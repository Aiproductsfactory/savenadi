"""Pydantic request/response models for the API."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ReadingIn(BaseModel):
    sensor_code: str
    ts: datetime | None = None
    values: dict[str, float] = Field(..., description="param_key -> value")


class IngestResult(BaseModel):
    reading_id: int
    severity: str
    anomaly_id: int | None = None
    alert_id: int | None = None
    evidence_ref: str | None = None


class LoginIn(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    full_name: str
    org: str


class SiteOut(BaseModel):
    id: int
    code: str
    name: str
    zone: str
    priority: str
    water_body: str
    site_type: str
    lat: float
    lon: float

    class Config:
        from_attributes = True


class AlertAck(BaseModel):
    status: str = Field("ack", pattern="^(ack|resolved)$")
    note: str | None = None


# ----------------------------------------------------------------- IoT layer ---


class TelemetrySample(BaseModel):
    sensor_code: str
    ts: datetime | None = None
    values: dict[str, float]


class TelemetryBatch(BaseModel):
    """Payload a field device publishes (over HTTP or MQTT). Devices batch to
    save power/bandwidth, especially on LoRaWAN/NB-IoT uplinks."""

    device_id: str
    fw: str | None = None
    rssi: int | None = None          # uplink signal strength (dBm)
    battery: float | None = None     # battery %
    readings: list[TelemetrySample]


class TelemetryResult(BaseModel):
    accepted: int
    alerts: list[int] = []
    evidence: list[str] = []


class Heartbeat(BaseModel):
    device_id: str
    fw: str | None = None
    rssi: int | None = None
    battery: float | None = None


class ProvisionIn(BaseModel):
    device_id: str
    site_id: int
    label: str
    hardware: str = "ESP32-MultiParam"
    uplink: str = "4G"
    firmware: str = "1.0.0"


class ProvisionOut(BaseModel):
    device_id: str
    key: str  # shown ONCE
    site_id: int
    label: str
    uplink: str


class OcemsIn(BaseModel):
    """Industry self-reported OCEMS reading (resolved by id or name)."""

    industry_id: int | None = None
    industry_name: str | None = None
    ts: datetime | None = None
    values: dict[str, float]


class CertificateRequest(BaseModel):
    """Optional override of the issuing officer; defaults to the logged-in user."""

    officer_name: str | None = None
    officer_role: str | None = None
    officer_org: str | None = None
