"""WhatsApp channel adapter — prepared, disabled.

n8n's 04-whatsapp workflow (inactive) receives the WhatsApp webhook, normalises it to
InboundMessage and calls POST /api/internal/channel/in with channel="whatsapp". The reply goes
back through n8n. Nothing else changes: same session logic, same agent, same tools.
"""

from django.conf import settings

ENABLED = getattr(settings, "WHATSAPP_ENABLED", False)


def normalize(payload: dict) -> dict:
    """Maps the n8n-normalised webhook body to the internal contract."""
    return {
        "channel": "whatsapp",
        "phone": payload.get("from") or payload.get("phone", ""),
        "text": payload.get("text") or payload.get("body", ""),
        "attachments": payload.get("attachments") or [],
    }
