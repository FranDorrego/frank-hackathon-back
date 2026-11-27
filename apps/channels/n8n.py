"""Events to n8n (post-case work and notifications).

If n8n is not configured or does not answer, the post-case work (building the case RAG) runs in a
background thread here, so the demo never depends on n8n being up.
"""

from __future__ import annotations

import logging
import threading

import httpx
from django.conf import settings
from django.db import close_old_connections

log = logging.getLogger(__name__)

WEBHOOK_PATHS = {
    "case.created": "/webhook/fh-case-created",
    "case.escalated": "/webhook/fh-case-created",
}


def _payload(case, event: str) -> dict:
    return {
        "event": event,
        "case_id": case.id,
        "reference": case.reference,
        "status": case.status,
        "urgency": case.urgency,
        "type": case.type,
        "client_first_name": case.client.first_name,
        "advisor_email": case.client.advisor.email,
        "panel_url": f"{settings.PUBLIC_BASE_URL}/panel/cases/{case.id}",
        "summary": case.summary[:1000],
    }


def _fallback_build(case_id: int) -> None:
    close_old_connections()
    try:
        from apps.cases.models import Case
        from apps.rag.services import build_case_rag

        build_case_rag(Case.objects.get(id=case_id))
    except Exception:  # noqa: BLE001
        log.exception("fallback case RAG build failed")
    finally:
        close_old_connections()


def emit_case_event(case, event: str, *, background: bool = True) -> bool:
    """Returns True if n8n accepted the event."""
    if case.is_eval:
        return False
    ok = False
    if settings.N8N_WEBHOOK_BASE and settings.N8N_SHARED_SECRET:
        try:
            resp = httpx.post(
                settings.N8N_WEBHOOK_BASE.rstrip("/") + WEBHOOK_PATHS.get(event, "/webhook/fh-case-created"),
                json=_payload(case, event),
                headers={"X-FH-Secret": settings.N8N_SHARED_SECRET},
                timeout=5,
            )
            ok = resp.status_code < 300
        except httpx.HTTPError as exc:
            log.warning("n8n webhook failed: %s", exc)
    if not ok and background and getattr(settings, "CASE_POSTWORK_THREAD", True):
        threading.Thread(target=_fallback_build, args=(case.id,), daemon=True).start()
    return ok
