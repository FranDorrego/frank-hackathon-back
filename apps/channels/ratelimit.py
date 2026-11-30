"""Public demo limits, counted from the database (works across gunicorn workers)."""

from __future__ import annotations

from django.conf import settings
from django.utils import timezone


def limits() -> dict[str, int]:
    out = {"sessions_per_ip_hour": 80, "messages_per_session": 40, "messages_per_ip_day": 1200}
    for part in (settings.DEMO_RATE_LIMIT or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if v.strip().isdigit():
                out[k.strip()] = int(v)
    return out


def client_ip(request) -> str | None:
    fwd = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR")


def session_allowed(ip: str | None) -> bool:
    from apps.cases.models import ChatSession

    since = timezone.now() - timezone.timedelta(hours=1)
    return ChatSession.objects.filter(ip=ip, created_at__gte=since).count() < limits()["sessions_per_ip_hour"]


def message_allowed(session) -> tuple[bool, str]:
    from apps.cases.models import ChatSession

    lim = limits()
    if session.turns >= lim["messages_per_session"]:
        return False, "session_limit"
    since = timezone.now() - timezone.timedelta(days=1)
    total = sum(ChatSession.objects.filter(ip=session.ip, created_at__gte=since).values_list("turns", flat=True))
    if session.ip and total >= lim["messages_per_ip_day"]:
        return False, "ip_limit"
    return True, ""
