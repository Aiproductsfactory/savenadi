"""Automated response orchestration (the 'Respond' pillar).

Given a confirmed anomaly, this decides and logs the graduated response the
proposal promises: valve isolation in ~90s, drone dispatch, and routing of
court-ready alerts to MPCB / CPCB / municipal bodies within ~5 minutes.

In this reference system the physical actuators (solenoid valves, drones) are
simulated, but the decision logic, timing and routing are real and auditable.
"""
from __future__ import annotations

from datetime import datetime, timezone


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def route_for(severity: str) -> list[str]:
    if severity == "severe":
        return ["MPCB", "CPCB", "Municipal"]
    if severity == "violation":
        return ["MPCB", "Municipal"]
    return ["MPCB"]


def plan_response(severity: str, *, nighttime: bool, site_type: str, attribution: dict | None) -> dict:
    """Produce the automated-response action log for an anomaly."""
    actions: list[dict] = []

    def act(action: str, target: str, eta_s: int, status: str = "executed", detail: str = ""):
        actions.append(
            {
                "ts": _now_iso(),
                "action": action,
                "target": target,
                "eta_seconds": eta_s,
                "status": status,
                "detail": detail,
            }
        )

    # 1) Containment — isolate the outfall valve for industrial discharge points.
    if severity in ("violation", "severe") and site_type == "outfall":
        act(
            "valve_isolation",
            "ETP outfall solenoid",
            90,
            detail="Automated isolation command issued to outfall valve controller.",
        )

    # 2) Visual confirmation — dispatch drone for severe / nighttime events.
    if severity == "severe" or (severity == "violation" and nighttime):
        act(
            "drone_dispatch",
            "DJI Matrice (multispectral)",
            240,
            detail="Autonomous waypoint mission to capture geotagged spill imagery.",
        )

    # 3) Notify regulators with evidence reference.
    for body in route_for(severity):
        act(
            "regulatory_alert",
            body,
            300,
            detail=f"Real-time alert with sensor evidence pushed to {body} dashboard.",
        )

    # 4) Attribution notice.
    if attribution:
        act(
            "polluter_attribution",
            attribution["industry_name"],
            300,
            detail=(
                f"Chemical fingerprint match (confidence {attribution['confidence']}) "
                f"to {attribution['industry_name']}, {attribution['midc_zone']}."
            ),
        )

    return {
        "severity": severity,
        "routed_to": route_for(severity),
        "actions": actions,
        "containment_eta_s": 90 if any(a["action"] == "valve_isolation" for a in actions) else None,
        "notify_eta_s": 300,
    }
