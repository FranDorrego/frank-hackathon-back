import json

from django.conf import settings
from django.http import JsonResponse


def latest(request):
    """The newest eval report committed under evals/reports/*.json, published as-is."""
    reports = sorted(settings.EVALS_REPORT_DIR.glob("*.json"))
    if not reports:
        return JsonResponse({"available": False})
    data = json.loads(reports[-1].read_text())
    data["available"] = True
    data["file"] = reports[-1].name
    return JsonResponse(data)
