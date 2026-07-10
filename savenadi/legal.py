"""Section 65B (Indian Evidence Act, 1872) / Section 63 (Bharatiya Sakshya
Adhiniyam, 2023) certificate generation.

Per *Arjun Panditrao Khotkar v. Kailash Kushanrao Gorantyal* (SC, 2020), an
electronic record is admissible only with a certificate from a person occupying
a responsible official position, identifying the record, describing how it was
produced, and confirming the system was operating properly. SaveNadi's
hash-chained logs are necessary but **not sufficient** without this human
attestation — so the platform generates the certificate for a named custodian
to issue (the legal gatekeeper flagged in the process study).
"""
from __future__ import annotations

from datetime import datetime, timezone

from .config import settings
from .models import Evidence


def build_certificate(ev: Evidence, *, officer_name: str, officer_role: str,
                      officer_org: str) -> dict:
    p = ev.payload
    site = p.get("site", {})
    sensor = p.get("sensor", {})
    viol = p.get("violation", {})
    coc = p.get("chain_of_custody", [])
    return {
        "ref": f"{ev.ref}-65B",
        "evidence_ref": ev.ref,
        "statute": "Section 65B, Indian Evidence Act 1872 (read with Section 63, "
                   "Bharatiya Sakshya Adhiniyam 2023)",
        "issued_at": datetime.now(timezone.utc).isoformat(),
        "deponent": {"name": officer_name, "designation": officer_role, "organisation": officer_org},
        "record_identification": (
            f"Continuous water-quality monitoring record for site {site.get('code')} "
            f"({site.get('name')}), {site.get('water_body')}, captured by sensor "
            f"{sensor.get('code')}; violation event at {viol.get('ts')}."),
        "manner_of_production": (
            "The electronic record was produced by the SaveNadi AI Pollution "
            "Intelligence Platform, a computer system used regularly to store and "
            "process water-quality telemetry, in the ordinary course of its "
            "activities. Readings were generated automatically by calibrated field "
            "sensors and transmitted over an authenticated channel; no manual entry "
            "was involved."),
        "operating_condition": (
            "Throughout the material period the computer system was operating "
            "properly. Where any sensor outage occurred it did not affect the "
            "accuracy or integrity of the record. Integrity is independently "
            "verifiable by the SHA-256 hash chain recorded below."),
        "integrity": {
            "content_sha256": ev.content_hash,
            "previous_link_sha256": ev.prev_hash,
            "records_in_chain_of_custody": len(coc),
        },
        "attestation": (
            "I, the deponent named above, occupying a responsible official position "
            "in relation to the operation of the said computer system, certify that "
            "the contents of the accompanying electronic record (evidence package "
            f"{ev.ref}) are true and were produced as stated. This certificate is "
            "issued under Section 65B(4)."),
    }


def render_certificate_pdf(cert: dict) -> str:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

    settings.ensure_dirs()
    out_path = settings.evidence_dir / f"{cert['ref']}.pdf"
    styles = getSampleStyleSheet()
    title = ParagraphStyle("T", parent=styles["Title"], fontSize=14,
                           textColor=colors.HexColor("#0b3d2e"))
    h = ParagraphStyle("H", parent=styles["Heading3"], fontSize=10.5,
                       textColor=colors.HexColor("#0b3d2e"))
    body = ParagraphStyle("B", parent=styles["Normal"], fontSize=9.5, leading=14)
    mono = ParagraphStyle("M", parent=styles["Normal"], fontName="Courier", fontSize=7.5)

    doc = SimpleDocTemplate(str(out_path), pagesize=A4, topMargin=18 * mm,
                            bottomMargin=18 * mm, leftMargin=18 * mm, rightMargin=18 * mm)
    el = [Paragraph("CERTIFICATE UNDER SECTION 65B", title),
          Paragraph(cert["statute"], body), Spacer(1, 5 * mm)]

    def section(label, text):
        el.append(Paragraph(label, h))
        el.append(Paragraph(text, body))
        el.append(Spacer(1, 3 * mm))

    d = cert["deponent"]
    section("Deponent (responsible official)",
            f"{d['name']}, {d['designation']}, {d['organisation']}.")
    section("1. Identification of the electronic record", cert["record_identification"])
    section("2. Manner of production", cert["manner_of_production"])
    section("3. Operating condition of the computer system", cert["operating_condition"])
    el.append(Paragraph("4. Integrity attestation (SHA-256 hash chain)", h))
    el.append(Paragraph(f"Evidence package: {cert['evidence_ref']}", body))
    el.append(Paragraph(f"Content hash: {cert['integrity']['content_sha256']}", mono))
    el.append(Paragraph(f"Previous link: {cert['integrity']['previous_link_sha256']}", mono))
    el.append(Paragraph(f"Chain-of-custody records: {cert['integrity']['records_in_chain_of_custody']}", body))
    el.append(Spacer(1, 4 * mm))
    section("Attestation", cert["attestation"])
    el.append(Spacer(1, 12 * mm))
    el.append(Paragraph("_______________________________", body))
    el.append(Paragraph(f"{d['name']} · {d['designation']}", body))
    el.append(Paragraph(f"Issued: {cert['issued_at'][:19]} UTC · Ref {cert['ref']}", mono))
    doc.build(el)
    return str(out_path)
