"""Endpoints called by n8n, authenticated with a shared secret header (X-FH-Secret)."""

from __future__ import annotations

import hmac
import json

from django.conf import settings
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.cases.models import Case

from .base import InboundMessage, collect_reply, session_for_phone
from .whatsapp import normalize


def _authorized(request) -> bool:
    secret = settings.N8N_SHARED_SECRET
    given = request.headers.get("X-FH-Secret", "")
    return bool(secret) and hmac.compare_digest(secret, given)


def _deny():
    return JsonResponse({"error": "forbidden"}, status=403)


@csrf_exempt
@require_POST
def channel_in(request):
    if not _authorized(request):
        return _deny()
    body = json.loads(request.body or b"{}")
    data = normalize(body) if body.get("channel") == "whatsapp" else body
    msg = InboundMessage(channel=data.get("channel", "whatsapp"), phone=data.get("phone", ""),
                         text=data.get("text", ""), attachments=data.get("attachments") or [])
    session = session_for_phone(msg.phone, msg.channel)
    if session is None:
        return JsonResponse({"error": "unknown_client"}, status=404)
    return JsonResponse(collect_reply(session, msg))


@csrf_exempt
@require_POST
def build_rag(request, case_id: int):
    if not _authorized(request):
        return _deny()
    from apps.rag.services import build_case_rag

    case = Case.objects.filter(id=case_id).first()
    if case is None:
        return JsonResponse({"error": "not_found"}, status=404)
    build_case_rag(case)
    return JsonResponse({"case_id": case.id, "rag_status": case.rag_status, "reference": case.reference})


@csrf_exempt
@require_POST
def notified(request, case_id: int):
    if not _authorized(request):
        return _deny()
    updated = Case.objects.filter(id=case_id).update(notified_at=timezone.now())
    return JsonResponse({"ok": bool(updated)})
