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


def live(request):
    """Progress of an eval run in flight (written by evals/run_evals.py after every case)."""
    path = settings.BASE_DIR / "evals" / "live_status.json"
    if not path.exists():
        return JsonResponse({"running": False})
    try:
        return JsonResponse(json.loads(path.read_text()))
    except ValueError:
        return JsonResponse({"running": False})
