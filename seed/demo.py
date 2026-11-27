"""Demo data: everything here is fictitious and marked as an example.

Advisor 1 (public demo login) owns Ana, Bruno, David and Emma. Advisor 2 owns Clara: it exists to
prove that one advisor cannot reach another advisor's clients.

Each policy carries a unique "canary" value that appears in no other policy. The isolation test
asks one client's RAG for another client's canary and requires it to be absent.
"""

from pathlib import Path

POLICY_DIR = Path(__file__).resolve().parent / "policies"

INSURER = "Seguradora Exemplo Atlântico (fictícia)"

ADVISORS = [
    {"username": "mediador.demo", "name": "Marta Demo (mediadora fictícia)", "email": "mediador.demo@example.com", "language": "pt", "public": True},
    {"username": "mediador.dois", "name": "Rui Dois (mediador fictício)", "email": "mediador.dois@example.com", "language": "pt", "public": False},
]

CLIENTS = [
    {"advisor": "mediador.demo", "name": "Ana Ferreira", "phone": "+351910000001", "language": "pt",
     "blurb": "Seguro automóvel · Renault Clio", "contract": {"type": "auto", "policy_number": "AUT-2026-004417", "file": "ana-auto-pt.md"},
     "canary": {"question": "Qual é o valor da franquia de danos próprios?", "value": "437"}},
    {"advisor": "mediador.demo", "name": "Bruno Costa", "phone": "+351910000002", "language": "pt",
     "blurb": "Multirriscos habitação · Porto", "contract": {"type": "home", "policy_number": "HAB-2026-118832", "file": "bruno-casa-pt.md"},
     "canary": {"question": "Qual é o limite de indemnização para danos por água?", "value": "3 180"}},
    {"advisor": "mediador.dois", "name": "Clara Mendes", "phone": "+351910000003", "language": "pt",
     "blurb": "Seguro de saúde · Plano Essencial", "contract": {"type": "health", "policy_number": "SAU-2026-076215", "file": "clara-saude-pt.md"},
     "canary": {"question": "Com quantos dias úteis de antecedência se pede a autorização prévia?", "value": "9 dias úteis"}},
    {"advisor": "mediador.demo", "name": "David Walsh", "phone": "+351910000004", "language": "en",
     "blurb": "Motor insurance · VW Golf", "contract": {"type": "auto", "policy_number": "AUT-2026-009931", "file": "david-auto-en.md"},
     "canary": {"question": "What is the own damage excess?", "value": "512"}},
    {"advisor": "mediador.demo", "name": "Emma Clarke", "phone": "+351910000005", "language": "en",
     "blurb": "Home insurance · Lisbon", "contract": {"type": "home", "policy_number": "HAB-2026-120457", "file": "emma-home-en.md"},
     "canary": {"question": "What is the escape of water limit?", "value": "2,740"}},
]


def markdown_to_pdf(md_text: str) -> bytes:
    import io
    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    st = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=2.2 * cm, rightMargin=2.2 * cm)
    story = []
    for block in md_text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        if block.startswith("# "):
            story.append(Paragraph(escape(block[2:]), st["Title"]))
        elif block.startswith("## "):
            story.append(Paragraph(escape(block[3:]), st["Heading2"]))
        else:
            story.append(Paragraph(escape(block), st["BodyText"]))
        story.append(Spacer(1, 4))
    doc.build(story)
    return buf.getvalue()
