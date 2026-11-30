"""Usage statistics of the site: who is looking at it, how often and from where.

POST /api/track is public and called by the pages themselves; GET /api/stats needs the panel login."""

import json
import re
import secrets
from datetime import timedelta
from urllib.parse import urlparse

from django.db.models import Count, Max, Min
from django.db.models.functions import TruncDate
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Visit

COOKIE = "fh_vid"
BOTS = re.compile(r"bot|crawl|spider|curl|python|headless|monitor|preview|wget|http-client", re.I)


def _device(ua: str) -> str:
    if re.search(r"ipad|tablet", ua, re.I):
        return "tablet"
    if re.search(r"mobi|iphone|android", ua, re.I):
        return "phone"
    return "desktop"


@csrf_exempt
@require_POST
def track(request):
    ua = request.META.get("HTTP_USER_AGENT", "")
    if not ua or BOTS.search(ua):
        return JsonResponse({"ok": True})
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        body = {}
    visitor = request.COOKIES.get(COOKIE, "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,40}", visitor):
        visitor = secrets.token_urlsafe(18)
    ref = str(body.get("referrer") or "")[:300]
    host = urlparse(ref).netloc if ref else ""
    Visit.objects.create(
        visitor=visitor,
        path=str(body.get("path") or "/")[:120],
        country=(request.META.get("HTTP_CF_IPCOUNTRY") or "")[:2].upper(),
        device=_device(ua),
        referrer="" if host == request.get_host() else host[:200],
        language=str(body.get("lang") or "")[:5],
    )
    resp = JsonResponse({"ok": True})
    resp.set_cookie(COOKIE, visitor, max_age=365 * 24 * 3600, httponly=True, samesite="Lax", secure=request.is_secure())
    return resp


@api_view(["GET"])
def stats(request):
    now = timezone.now()
    qs = Visit.objects.all()
    day = now - timedelta(hours=24)
    per_visitor = list(qs.values("visitor").annotate(n=Count("id"), first=Min("created_at"), last=Max("created_at"),
                                                     country=Max("country"), device=Max("device")).order_by("-last")[:60])

    def top(field, limit=12):
        return [{"key": r[field] or "—", "views": r["n"], "visitors": r["v"]}
                for r in qs.values(field).annotate(n=Count("id"), v=Count("visitor", distinct=True)).order_by("-n")[:limit]]

    return Response({
        "views": qs.count(),
        "visitors": qs.values("visitor").distinct().count(),
        "views_24h": qs.filter(created_at__gte=day).count(),
        "visitors_24h": qs.filter(created_at__gte=day).values("visitor").distinct().count(),
        "online_5min": qs.filter(created_at__gte=now - timedelta(minutes=5)).values("visitor").distinct().count(),
        "returning": sum(1 for v in qs.values("visitor").annotate(d=Count(TruncDate("created_at"), distinct=True)) if v["d"] > 1),
        "by_day": [{"day": r["d"].isoformat(), "views": r["n"], "visitors": r["v"]}
                   for r in qs.filter(created_at__gte=now - timedelta(days=14)).annotate(d=TruncDate("created_at")).values("d")
                   .annotate(n=Count("id"), v=Count("visitor", distinct=True)).order_by("d")],
        "by_country": top("country"),
        "by_path": top("path"),
        "by_device": top("device"),
        "by_referrer": top("referrer"),
        "visitors_list": [{"id": v["visitor"][:6], "views": v["n"], "first": v["first"], "last": v["last"],
                           "country": v["country"] or "—", "device": v["device"]} for v in per_visitor],
        "since": qs.aggregate(m=Min("created_at"))["m"],
    })
