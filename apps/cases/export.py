"""Case download: JSON (complete) and PDF (readable summary)."""

from __future__ import annotations

import io

from apps.agent.schema import FIELDS


def case_as_dict(case) -> dict:
    return {
        "reference": case.reference,
        "disclaimer": "Fictitious demo data — FRANK Hackathon project, not a FRANK product.",
        "status": case.status,
        "type": case.type,
        "urgency": case.urgency,
        "client": {"name": case.client.name, "phone": case.client.phone, "language": case.client.language},
        "contract": (
            {"type": case.contract.type, "policy_number": case.contract.policy_number, "insurer": case.contract.insurer_name}
            if case.contract else None
        ),
        "summary": case.summary,
        "data": case.data,
        "missing_fields": case.missing_fields,
        "cited_clauses": case.cited_clauses,
        "retrieved_clauses": case.retrieved_clauses,
        "requested_documents": case.requested_documents,
        "escalation_reason": case.escalation_reason,
        "files": [{"kind": f.kind, "name": f.original_name, "description": f.description} for f in case.files.all()],
        "transcript": [{"at": m.created_at.isoformat(), "role": m.role, "text": m.content} for m in case.messages.all()],
        "intake_started_at": case.intake_started_at,
        "intake_finished_at": case.intake_finished_at,
    }


def case_pdf(case) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, title=case.reference)
    st = getSampleStyleSheet()
    story = [
        Paragraph(f"Caso {case.reference}", st["Title"]),
        Paragraph("Dados fictícios de demonstração — projeto independente para o FRANK Hackathon.", st["Italic"]),
        Spacer(1, 8),
        Paragraph(f"<b>Cliente:</b> {escape(case.client.name)} · {escape(case.client.phone)}", st["Normal"]),
        Paragraph(f"<b>Tipo:</b> {case.type or '-'} · <b>Estado:</b> {case.status} · <b>Urgência:</b> {case.urgency}", st["Normal"]),
        Spacer(1, 8),
        Paragraph("Resumo", st["Heading2"]),
        Paragraph(escape(case.summary or "-"), st["Normal"]),
        Paragraph("Dados recolhidos", st["Heading2"]),
    ]
    rows = [[FIELDS.get(k, {}).get("label", k), str(v)] for k, v in (case.data or {}).items()]
    if rows:
        table = Table([[Paragraph(escape(a), st["Normal"]), Paragraph(escape(b), st["Normal"])] for a, b in rows], colWidths=[6 * cm, 11 * cm])
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, "#999999"), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story.append(table)
    if case.cited_clauses:
        story.append(Paragraph("Cláusulas citadas", st["Heading2"]))
        for c in case.cited_clauses:
            story.append(Paragraph(f"{escape(c.get('clause', ''))} — {escape(c.get('source', ''))}", st["Normal"]))
    story.append(Paragraph("Transcrição", st["Heading2"]))
    for m in case.messages.all():
        story.append(Paragraph(f"<b>{m.role}</b> ({m.created_at:%H:%M}): {escape(m.content)}", st["Normal"]))
        story.append(Spacer(1, 3))
    doc.build(story)
    return buf.getvalue()
