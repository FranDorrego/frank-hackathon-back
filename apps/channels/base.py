"""Channel interface: one inbound/outbound contract for web today and WhatsApp tomorrow.

Inbound:  InboundMessage(channel, phone|session_token, text, attachments)
Outbound: the agent's event stream (token/tool/done...) — a channel decides how to deliver it
          (SSE for web; a single concatenated reply for WhatsApp via n8n).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.utils import timezone

from apps.agent.loop import run_turn
from apps.agent.prompts import render_system
from apps.cases.models import Case, ChatSession
from apps.clients.models import Client


@dataclass
class InboundMessage:
    channel: str
    text: str
    phone: str = ""
    session_token: str = ""
    attachments: list[dict] = field(default_factory=list)


def open_session(client: Client, channel: str, ip: str | None, *, is_eval: bool = False) -> ChatSession:
    case = Case.objects.create(client=client, status="intake", is_eval=is_eval, missing_fields=["tipo_sinistro"])
    case.system_prompt = render_system(client)
    case.save(update_fields=["system_prompt"])
    return ChatSession.objects.create(client=client, case=case, channel=channel, language=client.language, ip=ip)


def session_for_phone(phone: str, channel: str) -> ChatSession | None:
    """WhatsApp: reuse the client's open intake session from the last 24h, or start one."""
    client = Client.objects.filter(phone=phone).first()
    if client is None:
        return None
    since = timezone.now() - timezone.timedelta(hours=24)
    session = (
        ChatSession.objects.filter(client=client, channel=channel, last_seen_at__gte=since, case__status="intake")
        .order_by("-last_seen_at")
        .first()
    )
    return session or open_session(client, channel, None)


def collect_reply(session: ChatSession, msg: InboundMessage) -> dict:
    """Non-streaming delivery (used by n8n channels)."""
    text, events = "", []
    for event in run_turn(session, msg.text, msg.attachments, channel=msg.channel):
        if event["type"] == "token":
            text += event["text"]
        elif event["type"] == "reset":
            text = ""
        elif event["type"] == "replace":
            text = event["text"]
        else:
            events.append(event)
    return {"reply": text.strip(), "events": events, "case_reference": session.case.reference}
