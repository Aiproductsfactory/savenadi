"""Auto-generated MPCB Monthly Progress Report (MPR).

The proposal notes MPCB already files monthly progress reports to the Jal Shakti
Ministry on 50+ polluted river stretches — manually. This module assembles that
report automatically from the continuous monitoring record and renders it as a
CPCB/NGT-aligned PDF: per-water-body compliance, violation counts, attributed
polluters, evidence sealed, and IoT fleet uptime.
"""
from __future__ import annotations

import calendar
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import devices as devices_mod
from .config import settings
from .models import Alert, Anomaly, Evidence, Industry, Reading, Site
from .standards import SEVERITY_RANK


def _month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    start = datetime(year, month, 1, tzinfo=timezone.utc)
    last_day = calendar.monthrange(year, month)[1]
    end = datetime(year, month, last_day, 23, 59, 59, tzinfo=timezone.utc)
    return start, end


def mpr_data(db: Session, year: int, month: int) -> dict:
    start, end = _month_bounds(year, month)

    def count(model, *conds):
        q = select(func.count(model.id)).where(model.ts >= start, model.ts <= end)
        for c in conds:
            q = q.where(c)
        return db.scalar(q) or 0

    totals = {
        "readings": count(Reading),
        "anomalies": count(Anomaly),
        "violations": count(Anomaly, Anomaly.severity == "violation"),
        "severe": count(Anomaly, Anomaly.severity == "severe"),
        "nighttime_events": count(Anomaly, Anomaly.nighttime == True),  # noqa: E712
        "alerts": count(Alert),
        "alerts_resolved": count(Alert, Alert.status == "resolved"),
        "evidence_sealed": db.scalar(
            select(func.count(Evidence.id)).where(Evidence.ts >= start, Evidence.ts <= end)
        ) or 0,
    }

    # Per-water-body compliance summary.
    sites = db.scalars(select(Site)).all()
    wb: dict[str, dict] = {}
    for s in sites:
        b = wb.setdefault(s.water_body, {
            "water_body": s.water_body, "zone": s.zone, "priority": s.priority,
            "sites": 0, "readings": 0, "violations": 0, "severe": 0, "worst": "ok"})
        b["sites"] += 1
        b["readings"] += db.scalar(
            select(func.count(Reading.id)).where(
                Reading.site_id == s.id, Reading.ts >= start, Reading.ts <= end)) or 0
        anoms = db.scalars(
            select(Anomaly).where(Anomaly.site_id == s.id,
                                  Anomaly.ts >= start, Anomaly.ts <= end)).all()
        for a in anoms:
            if a.severity == "violation":
                b["violations"] += 1
            elif a.severity == "severe":
                b["severe"] += 1
            if SEVERITY_RANK.get(a.severity, 0) > SEVERITY_RANK.get(b["worst"], 0):
                b["worst"] = a.severity
    water_bodies = sorted(wb.values(),
                          key=lambda x: (x["severe"], x["violations"]), reverse=True)

    # Top attributed polluters in the period.
    rows = db.execute(
        select(Alert.suspect_industry_id, func.count(Alert.id))
        .where(Alert.ts >= start, Alert.ts <= end, Alert.suspect_industry_id.isnot(None))
        .group_by(Alert.suspect_industry_id)
        .order_by(func.count(Alert.id).desc()).limit(10)
    ).all()
    top_polluters = []
    for ind_id, n in rows:
        ind = db.get(Industry, ind_id)
        if ind:
            top_polluters.append({"industry": ind.name, "sector": ind.sector,
                                  "midc_zone": ind.midc_zone, "consent_no": ind.consent_no,
                                  "water_body": ind.water_body, "alerts": n})

    # OCEMS cross-check outcomes in the period (the under-reporting / disconnection findings).
    ocems_rows = db.execute(
        select(Alert.ocems_verdict, func.count(Alert.id))
        .where(Alert.ts >= start, Alert.ts <= end, Alert.ocems_verdict.isnot(None))
        .group_by(Alert.ocems_verdict)
    ).all()
    ocems_crosscheck = {v: c for v, c in ocems_rows}

    fleet = devices_mod.fleet_status(db)
    compliant_sites = sum(1 for b in wb.values() if b["violations"] == 0 and b["severe"] == 0)

    return {
        "title": "Monthly Progress Report — Water Quality Monitoring",
        "authority": "Maharashtra Pollution Control Board (MPCB)",
        "submitted_to": "Ministry of Jal Shakti / CPCB / NGT (OA No. 673/2018)",
        "period": f"{calendar.month_name[month]} {year}",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "totals": totals,
        "site_compliance": {
            "total_sites": len(sites),
            "compliant_water_bodies": compliant_sites,
            "non_compliant_water_bodies": len(wb) - compliant_sites,
        },
        "water_bodies": water_bodies,
        "top_polluters": top_polluters,
        "ocems_crosscheck": ocems_crosscheck,
        "fleet": {"total": fleet["total"], "online": fleet["online"],
                  "offline": fleet["offline"], "by_uplink": fleet["by_uplink"]},
    }


def render_mpr_pdf(data: dict) -> str:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle)

    settings.ensure_dirs()
    safe_period = data["period"].replace(" ", "_")
    out_path = settings.evidence_dir / f"MPR_{safe_period}.pdf"

    styles = getSampleStyleSheet()
    title = ParagraphStyle("T", parent=styles["Title"], fontSize=16,
                           textColor=colors.HexColor("#0b3d2e"))
    h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=12,
                        textColor=colors.HexColor("#0b3d2e"))
    small = ParagraphStyle("S", parent=styles["Normal"], fontSize=8, textColor=colors.grey)

    doc = SimpleDocTemplate(str(out_path), pagesize=A4,
                            topMargin=16 * mm, bottomMargin=16 * mm,
                            leftMargin=15 * mm, rightMargin=15 * mm)
    el = []
    el.append(Paragraph("SaveNadi · " + data["title"], title))
    el.append(Paragraph(f"{data['authority']} — {data['period']}", small))
    el.append(Paragraph(f"Submitted to: {data['submitted_to']}", small))
    el.append(Paragraph(f"Auto-generated {data['generated_at'][:19]} UTC from continuous "
                        f"monitoring record.", small))
    el.append(Spacer(1, 5 * mm))

    t = data["totals"]
    el.append(Paragraph("1. Monitoring Summary", h2))
    summ = [
        ["Readings ingested", f"{t['readings']:,}", "Anomalies detected", str(t["anomalies"])],
        ["Violations", str(t["violations"]), "Severe events", str(t["severe"])],
        ["Nighttime-window events", str(t["nighttime_events"]), "Alerts raised", str(t["alerts"])],
        ["Alerts resolved", str(t["alerts_resolved"]), "Evidence packages sealed",
         str(t["evidence_sealed"])],
    ]
    tb = Table(summ, colWidths=[48 * mm, 32 * mm, 50 * mm, 30 * mm])
    tb.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#e8f1ee")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#e8f1ee")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8cfc8"))]))
    el.append(tb)
    el.append(Spacer(1, 5 * mm))

    el.append(Paragraph("2. Per-Water-Body Compliance", h2))
    rows = [["Water Body", "Zone", "Priority", "Sites", "Readings", "Viol.", "Severe", "Worst"]]
    for b in data["water_bodies"]:
        rows.append([b["water_body"], b["zone"], b["priority"], str(b["sites"]),
                     f"{b['readings']:,}", str(b["violations"]), str(b["severe"]),
                     b["worst"].upper()])
    wt = Table(rows, repeatRows=1, colWidths=[40*mm, 30*mm, 18*mm, 14*mm, 24*mm, 14*mm, 16*mm, 18*mm])
    wt.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b3d2e")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cdddd8"))]))
    el.append(wt)
    el.append(Spacer(1, 5 * mm))

    el.append(Paragraph("3. Attributed Polluters (AI Chemical Fingerprinting)", h2))
    if data["top_polluters"]:
        prows = [["Industry", "Sector", "MIDC Zone", "Consent No.", "Alerts"]]
        for p in data["top_polluters"]:
            prows.append([p["industry"], p["sector"], p["midc_zone"],
                          p.get("consent_no") or "—", str(p["alerts"])])
        pt = Table(prows, repeatRows=1, colWidths=[50*mm, 26*mm, 36*mm, 40*mm, 16*mm])
        pt.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0b3d2e")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cdddd8"))]))
        el.append(pt)
    else:
        el.append(Paragraph("No attributed violations in this period.", small))
    el.append(Spacer(1, 5 * mm))

    oc = data.get("ocems_crosscheck") or {}
    el.append(Paragraph("4. OCEMS Cross-Verification Findings", h2))
    if oc:
        el.append(Paragraph(
            "Independent cross-check of industry self-reported OCEMS against SaveNadi "
            "ambient sensors: " + "; ".join(
                f"{k.replace('_',' ')}: {v}" for k, v in oc.items()) + ".",
            styles["Normal"]))
        el.append(Paragraph(
            "Divergence and data-gap findings indicate units whose own monitoring "
            "under-reported or was offline during a detected violation.", small))
    else:
        el.append(Paragraph("No OCEMS divergences or data-gaps recorded this period.", small))
    el.append(Spacer(1, 5 * mm))

    f = data["fleet"]
    el.append(Paragraph("5. IoT Sensor Fleet Status", h2))
    el.append(Paragraph(
        f"{f['online']}/{f['total']} devices online · {f['offline']} offline · "
        f"uplinks: {', '.join(f'{k}:{v}' for k, v in f['by_uplink'].items())}.",
        styles["Normal"]))
    el.append(Spacer(1, 8 * mm))
    el.append(Paragraph(
        "This report is auto-generated by the SaveNadi platform from immutable, "
        "hash-chained monitoring records and is suitable for submission under the "
        "NGT directions on polluted river stretches.", small))

    doc.build(el)
    return str(out_path)
