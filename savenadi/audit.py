"""Tamper-evident, hash-chained audit log (the integrity backbone of 'Enforce').

Each entry stores sha256(prev_hash + canonical(content)). Any modification to a
historical record breaks every subsequent hash, so the chain is verifiable and
court-defensible — the proposal's "immutable sensor logs, chain of custody".
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AuditLog

GENESIS = "0" * 64


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(prev_hash: str, content: dict) -> str:
    return hashlib.sha256((prev_hash + _canonical(content)).encode()).hexdigest()


def last_hash(db: Session) -> str:
    row = db.scalar(select(AuditLog).order_by(AuditLog.id.desc()).limit(1))
    return row.content_hash if row else GENESIS


def record(db: Session, *, actor: str, event: str, detail: dict) -> AuditLog:
    prev = last_hash(db)
    content = {"actor": actor, "event": event, "detail": detail}
    entry = AuditLog(
        actor=actor,
        event=event,
        detail=detail,
        prev_hash=prev,
        content_hash=compute_hash(prev, content),
    )
    db.add(entry)
    db.flush()
    return entry


def verify_chain(db: Session) -> dict:
    """Re-walk the chain and report the first break, if any."""
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.asc())).all()
    prev = GENESIS
    for row in rows:
        content = {"actor": row.actor, "event": row.event, "detail": row.detail}
        expected = compute_hash(prev, content)
        if row.prev_hash != prev or row.content_hash != expected:
            return {"valid": False, "broken_at_id": row.id, "checked": len(rows)}
        prev = row.content_hash
    return {"valid": True, "broken_at_id": None, "checked": len(rows)}
