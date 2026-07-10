"""Court-ready evidence package assembly (the 'Enforce' pillar).

Builds an immutable, hash-chained evidence record from an alert + its anomaly,
reading, attribution and the surrounding sensor log, then renders a CPCB/NGT
formatted PDF. The package hash links into the same audit chain, giving a
verifiable chain of custody.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .config import settings
from .models import Alert, Anomaly, Evidence, Industry, Reading, Sensor, Site


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _consent_exceedances(industry, breached: list) -> list:
    """Which breached parameters exceed the unit's own consented limits (CTO)."""
    limits = industry.consent_limits or {}
    out = []
    for b in breached or []:
        lim = limits.get(b["param"])
        if lim is not None and isinstance(b.get("value"), (int, float)) and b["value"] > lim:
            out.append({"param": b["param"], "label": b["label"],
                        "value": b["value"], "consent_limit": lim})
    return out


def _next_ref(db: Session) -> str:
    year = datetime.now(timezone.utc).year
    count = db.scalar(select(Evidence.id).order_by(Evidence.id.desc()).limit(1)) or 0
    return f"SNE-{year}-{count + 1:06d}"


def build_package(db: Session, alert: Alert) -> Evidence:
    anomaly = db.get(Anomaly, alert.anomaly_id)
    reading = db.get(Reading, anomaly.reading_id)
    site = db.get(Site, alert.site_id)
    sensor = db.get(Sensor, anomaly.sensor_id)
    industry = (
        db.get(Industry, alert.suspect_industry_id)
        if alert.suspect_industry_id
        else None
    )

    # Surrounding sensor log (chain-of-custody window): +/- 15 min around event.
    lo = anomaly.ts - timedelta(minutes=15)
    hi = anomaly.ts + timedelta(minutes=15)
    window = db.scalars(
        select(Reading)
        .where(Reading.sensor_id == sensor.id, Reading.ts >= lo, Reading.ts <= hi)
        .order_by(Reading.ts.asc())
    ).all()

    payload = {
        "ref": _next_ref(db),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "standard": "CPCB Schedule VI / NGT OA No. 673/2018",
        "site": {
            "code": site.code,
            "name": site.name,
            "zone": site.zone,
            "priority": site.priority,
            "water_body": site.water_body,
            "lat": site.lat,
            "lon": site.lon,
        },
        "sensor": {"code": sensor.code, "kind": sensor.kind},
        "violation": {
            "ts": anomaly.ts.isoformat(),
            "severity": anomaly.severity,
            "score": anomaly.score,
            "method": anomaly.method,
            "nighttime": anomaly.nighttime,
            "summary": anomaly.summary,
            "breached": anomaly.breached,
        },
        "attribution": (
            {
                "industry": industry.name,
                "sector": industry.sector,
                "midc_zone": industry.midc_zone,
                "consent_no": industry.consent_no,
                "confidence": alert.suspect_confidence,
                "consent_limits": industry.consent_limits,
                "consent_exceedances": _consent_exceedances(industry, anomaly.breached),
            }
            if industry
            else None
        ),
        "automated_response": alert.actions,
        "risk_forecast": alert.risk_forecast,
        "ocems_verification": alert.ocems_detail,
        "chain_of_custody": [
            {"ts": r.ts.isoformat(), "values": r.values, "severity": r.severity}
            for r in window
        ],
    }

    content_hash = hashlib.sha256(_canonical(payload).encode()).hexdigest()
    prev_hash = audit.last_hash(db)

    ev = Evidence(
        alert_id=alert.id,
        ref=payload["ref"],
        payload=payload,
        content_hash=content_hash,
        prev_hash=prev_hash,
    )
    db.add(ev)
    db.flush()

    audit.record(
        db,
        actor="system",
        event="evidence_sealed",
        detail={"ref": ev.ref, "alert_id": alert.id, "content_hash": content_hash},
    )

    # Render PDF (best-effort; package is valid even if PDF rendering is skipped).
    try:
        ev.pdf_path = render_pdf(ev)
    except Exception as exc:  # pragma: no cover - rendering must never block sealing
        ev.pdf_path = None
        audit.record(
            db,
            actor="system",
            event="evidence_pdf_error",
            detail={"ref": ev.ref, "error": str(exc)},
        )
    db.flush()
    return ev


# ----------------------------------------------------------------- PDF render --


def render_pdf(ev: Evidence) -> str:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        SimpleDocTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
    )

    settings.ensure_dirs()
    out_path = settings.evidence_dir / f"{ev.ref}.pdf"
    p = ev.payload

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle("Mono", fontName="Courier", fontSize=7, leading=9))
    title = ParagraphStyle(
        "DocTitle", parent=styles["Title"], fontSize=16, textColor=colors.HexColor("#0b3d2e")
    )
    h2 = ParagraphStyle(
        "H2", parent=styles["Heading2"], fontSize=11, textColor=colors.HexColor("#0b3d2e")
    )
    small = ParagraphStyle("Small", parent=styles["Normal"], fontSize=8, textColor=colors.grey)

    doc = SimpleDocTemplate(
        str(out_path), pagesize=A4,
        topMargin=18 * mm, bottomMargin=18 * mm, leftMargin=16 * mm, rightMargin=16 * mm,
    )
    el = []

    el.append(Paragraph("SaveNadi — Environmental Violation Evidence Package", title))
    el.append(Paragraph(
        "Government of Maharashtra · Ministry of Environment & Climate Change", small))
    el.append(Paragraph(f"Conforms to: {p['standard']}", small))
    el.append(Spacer(1, 6 * mm))

    meta = [
        ["Evidence Ref", p["ref"], "Generated (UTC)", p["generated_at"][:19]],
        ["Site", p["site"]["name"], "Water Body", p["site"]["water_body"]],
        ["Site Code", p["site"]["code"], "Zone / Priority",
         f"{p['site']['zone']} / {p['site']['priority']}"],
        ["Sensor", p["sensor"]["code"],
         "Coordinates", f"{p['site']['lat']:.5f}, {p['site']['lon']:.5f}"],
    ]
    t = Table(meta, colWidths=[28 * mm, 60 * mm, 32 * mm, 58 * mm])
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#e8f1ee")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#e8f1ee")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8cfc8")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    el.append(t)
    el.append(Spacer(1, 5 * mm))

    v = p["violation"]
    el.append(Paragraph("1. Violation Summary", h2))
    el.append(Paragraph(
        f"<b>{v['severity'].upper()}</b> detected at {v['ts'][:19]} UTC "
        f"(method: {v['method']}, anomaly score: {v['score']}"
        + (", NIGHTTIME DISCHARGE WINDOW" if v["nighttime"] else "") + ").",
        styles["Normal"]))
    el.append(Paragraph(v["summary"], styles["Normal"]))
    el.append(Spacer(1, 3 * mm))

    if v["breached"]:
        rows = [["Parameter", "Measured", "CPCB Limit", "Severity", "z-score"]]
        for b in v["breached"]:
            rows.append([
                b["label"], f"{b['value']} {b['unit']}",
                str(b["limit"]), b["severity"].upper(), str(b.get("zscore", "-")),
            ])
        bt = Table(rows, colWidths=[44 * mm, 34 * mm, 32 * mm, 30 * mm, 24 * mm])
        bt.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b3d2e")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8cfc8")),
        ]))
        el.append(bt)
    el.append(Spacer(1, 5 * mm))

    if p["attribution"]:
        a = p["attribution"]
        el.append(Paragraph("2. Polluter Attribution (AI Chemical Fingerprinting)", h2))
        el.append(Paragraph(
            f"Effluent signature matched to <b>{a['industry']}</b> "
            f"({a['sector']}, {a['midc_zone']}; consent {a.get('consent_no') or 'N/A'}) "
            f"with confidence {a['confidence']}.", styles["Normal"]))
        el.append(Spacer(1, 5 * mm))

    ov = p.get("ocems_verification") or {}
    if ov and ov.get("verdict") not in (None, "not_applicable"):
        labels = {"divergent": "DIVERGENCE — suspected under-reporting",
                  "data_gap": "OCEMS DATA GAP — possible disconnection",
                  "corroborated": "CORROBORATED by OCEMS"}
        el.append(Paragraph("2b. OCEMS Cross-Verification", h2))
        el.append(Paragraph(
            f"<b>{labels.get(ov['verdict'], ov['verdict'].upper())}.</b> {ov.get('reason','')}",
            styles["Normal"]))
        el.append(Paragraph(
            f"Independent ambient sensors: {ov.get('ambient_severity','?')} · "
            f"Industry self-reported OCEMS: {ov.get('ocems_severity') or 'no data'}.",
            small))
        el.append(Spacer(1, 5 * mm))

    if p.get("risk_forecast"):
        rf = p["risk_forecast"]
        el.append(Paragraph("3. Predictive Risk Forecast", h2))
        el.append(Paragraph(
            f"Downstream risk: <b>{rf.get('risk_level')}</b> "
            f"(score {rf.get('risk_score')}); rising parameters: "
            f"{', '.join(rf.get('rising_parameters') or []) or 'none'}.",
            styles["Normal"]))
        el.append(Spacer(1, 5 * mm))

    el.append(Paragraph("4. Automated Response Log", h2))
    for act in (p.get("automated_response") or []):
        el.append(Paragraph(
            f"&bull; [{act['ts'][11:19]}] {act['action']} &rarr; {act['target']} "
            f"(ETA {act['eta_seconds']}s, {act['status']}). {act.get('detail','')}",
            styles["Normal"]))
    el.append(Spacer(1, 5 * mm))

    el.append(Paragraph("5. Chain of Custody — Sensor Log (±15 min)", h2))
    el.append(Paragraph(
        f"{len(p['chain_of_custody'])} immutable timestamped readings retained.", small))
    coc_rows = [["Timestamp (UTC)", "pH", "DO", "COD", "Cr", "As", "Hg", "Sev"]]
    for r in p["chain_of_custody"][::max(1, len(p["chain_of_custody"]) // 20)]:
        vals = r["values"]
        coc_rows.append([
            r["ts"][11:19],
            f"{vals.get('ph','-')}", f"{vals.get('do','-')}", f"{vals.get('cod','-')}",
            f"{vals.get('chromium','-')}", f"{vals.get('arsenic','-')}",
            f"{vals.get('mercury','-')}", r["severity"][:4],
        ])
    ct = Table(coc_rows, repeatRows=1)
    ct.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 6.5),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b3d2e")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cdddd8")),
    ]))
    el.append(ct)
    el.append(Spacer(1, 6 * mm))

    el.append(Paragraph("6. Integrity Attestation", h2))
    el.append(Paragraph(
        "This package is sealed in a SHA-256 hash chain. Any alteration of the "
        "record invalidates the content hash and every subsequent link.", styles["Normal"]))
    el.append(Paragraph(f"Content SHA-256: {ev.content_hash}", styles["Mono"]))
    el.append(Paragraph(f"Previous link:   {ev.prev_hash}", styles["Mono"]))
    el.append(Spacer(1, 4 * mm))
    el.append(Paragraph(
        "Generated by SaveNadi AI Pollution Intelligence Platform. "
        "Admissible as continuous-monitoring evidence per NGT directions on "
        "polluted river stretches.", small))

    doc.build(el)
    return str(out_path)
