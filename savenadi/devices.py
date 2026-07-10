"""IoT device registry: provisioning, key-based authentication, heartbeats, fleet.

Physical field nodes authenticate with a per-device key (sent as the
``X-Device-Key`` header or in the MQTT payload). Keys are shown once at
provisioning time and stored only as PBKDF2 hashes — the same scheme used for
user passwords in :mod:`savenadi.auth`.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import hash_password, verify_password
from .models import Device, Sensor, Site

# A device is considered offline if no telemetry/heartbeat within this window.
OFFLINE_AFTER = timedelta(minutes=3)


def generate_key() -> str:
    return "sk_" + secrets.token_urlsafe(24)


def provision(
    db: Session, *, device_id: str, site_id: int, label: str,
    hardware: str = "ESP32-MultiParam", uplink: str = "4G", firmware: str = "1.0.0",
) -> tuple[Device, str]:
    """Create a device and return (device, plaintext_key). Key is shown once."""
    key = generate_key()
    dev = Device(
        device_id=device_id, site_id=site_id, label=label, hardware=hardware,
        uplink=uplink, firmware=firmware, key_hash=hash_password(key),
        status="provisioned",
    )
    db.add(dev)
    db.flush()
    return dev, key


def authenticate(db: Session, device_id: str, key: str) -> Device | None:
    dev = db.scalar(select(Device).where(Device.device_id == device_id))
    if dev is None or not verify_password(key, dev.key_hash):
        return None
    return dev


def touch(db: Session, dev: Device, *, rssi: int | None = None,
          battery: float | None = None, n_msgs: int = 1) -> None:
    """Record a successful contact (telemetry or heartbeat) from a device."""
    dev.last_seen = datetime.now(timezone.utc)
    dev.status = "online"
    if rssi is not None:
        dev.last_rssi = rssi
    if battery is not None:
        dev.last_battery = battery
    dev.msg_count += n_msgs


def _is_online(dev: Device, now: datetime) -> bool:
    if dev.last_seen is None:
        return False
    ls = dev.last_seen
    if ls.tzinfo is None:
        ls = ls.replace(tzinfo=timezone.utc)
    return (now - ls) <= OFFLINE_AFTER


def fleet_status(db: Session) -> dict:
    now = datetime.now(timezone.utc)
    devices = db.scalars(select(Device)).all()
    rows = []
    online = 0
    for d in devices:
        up = _is_online(d, now)
        online += int(up)
        site = db.get(Site, d.site_id)
        ls = d.last_seen
        if ls and ls.tzinfo is None:
            ls = ls.replace(tzinfo=timezone.utc)
        rows.append({
            "device_id": d.device_id, "label": d.label, "hardware": d.hardware,
            "uplink": d.uplink, "firmware": d.firmware,
            "site": site.name if site else None,
            "site_id": d.site_id,
            "status": "online" if up else ("offline" if d.last_seen else "provisioned"),
            "last_seen": ls.isoformat() if ls else None,
            "rssi": d.last_rssi, "battery": d.last_battery, "msg_count": d.msg_count,
        })
    rows.sort(key=lambda r: (r["status"] != "online", r["label"]))
    return {
        "total": len(devices), "online": online, "offline": len(devices) - online,
        "by_uplink": _count_by(devices, "uplink"),
        "devices": rows, "generated_at": now.isoformat(),
    }


def _count_by(devices, attr) -> dict:
    out: dict[str, int] = {}
    for d in devices:
        out[getattr(d, attr)] = out.get(getattr(d, attr), 0) + 1
    return out
