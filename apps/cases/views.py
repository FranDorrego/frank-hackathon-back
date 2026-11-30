import json
import time

from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.utils import timezone
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.rag.client import RagError
from apps.rag.services import answer_with_citations, query_case

from .export import case_as_dict, case_pdf
from .models import Case
from .serializers import AgentRunSerializer, CaseDetailSerializer, CaseListSerializer

PANEL_STATUSES = {"ready_for_advisor", "in_progress", "closed", "escalated"}


def advisor_cases(user):
    return Case.objects.filter(client__advisor__user=user).select_related("client", "contract")


class CaseViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    def get_queryset(self):
        qs = advisor_cases(self.request.user)
        if self.action == "list":  # a test conversation opens like any other case; only the lists are split
            if self.request.query_params.get("eval") == "only":
                qs = qs.filter(is_eval=True)
            elif self.request.query_params.get("include_eval") != "1":
                qs = qs.filter(is_eval=False)
        if s := self.request.query_params.get("status"):
            qs = qs.filter(status=s)
        if c := self.request.query_params.get("client"):
            qs = qs.filter(client_id=c)
        if self.action == "list" and self.request.query_params.get("include_intake") != "1":
            qs = qs.exclude(status="intake", messages__isnull=True)
        if self.action == "retrieve":
            qs = qs.prefetch_related("messages", "files")
        return qs.distinct()

    def get_serializer_class(self):
        return CaseListSerializer if self.action == "list" else CaseDetailSerializer

    def partial_update(self, request, *args, **kwargs):
        case = self.get_object()
        new_status = request.data.get("status")
        if new_status not in PANEL_STATUSES:
            return Response({"error": "invalid_status", "allowed": sorted(PANEL_STATUSES)}, status=400)
        case.status = new_status
        case.save(update_fields=["status", "updated_at"])
        return Response(CaseDetailSerializer(case).data)

    def update(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    @action(detail=True, methods=["get"])
    def trace(self, request, pk=None):
        case = self.get_object()
        runs = case.runs.all()
        totals = {
            "steps": runs.filter(kind="llm").count(),
            "tool_calls": runs.filter(kind="tool").count(),
            "retries": runs.filter(kind="retry").count(),
            "errors": runs.filter(kind="error").count(),
            "guardrails": runs.filter(kind="guardrail").count(),
            "tokens_in": sum(r.tokens_in for r in runs),
            "tokens_out": sum(r.tokens_out for r in runs),
            "cache_read_tokens": sum(r.cache_read_tokens for r in runs),
            "latency_ms": sum(r.latency_ms for r in runs if r.kind == "llm"),
        }
        return Response({"totals": totals, "runs": AgentRunSerializer(runs, many=True).data})

    @action(detail=True, methods=["get"])
    def export(self, request, pk=None):
        case = self.get_object()
        fmt = request.query_params.get("format") or "json"
        if fmt == "pdf":
            resp = HttpResponse(case_pdf(case), content_type="application/pdf")
            resp["Content-Disposition"] = f'attachment; filename="{case.reference}.pdf"'
            return resp
        resp = HttpResponse(json.dumps(case_as_dict(case), ensure_ascii=False, indent=2, default=str),
                            content_type="application/json")
        resp["Content-Disposition"] = f'attachment; filename="{case.reference}.json"'
        return resp

    @action(detail=True, methods=["post"])
    def ask(self, request, pk=None):
        case = self.get_object()
        question = (request.data.get("question") or "").strip()[:1000]
        if not question:
            return Response({"error": "question_required"}, status=400)
        try:
            fragments = query_case(case, question)
        except RagError as exc:
            return Response({"error": "rag_unavailable", "detail": str(exc), "rag_status": case.rag_status}, status=503)
        return Response(answer_with_citations(question, fragments, request.user.advisor.language))

    @action(detail=True, methods=["post"], url_path="rebuild-rag")
    def rebuild_rag(self, request, pk=None):
        from apps.rag.services import build_case_rag

        case = self.get_object()
        build_case_rag(case)
        return Response({"rag_status": case.rag_status})

    @action(detail=True, methods=["get"], url_path=r"files/(?P<file_id>\d+)")
    def file(self, request, pk=None, file_id=None):
        case = self.get_object()
        f = case.files.filter(id=file_id).first()
        if f is None:
            raise Http404
        return FileResponse(f.file.open("rb"), filename=f.original_name or None)


def cases_stream(request):
    """SSE of new/updated cases for the dashboard. EventSource cannot send headers, so the access
    token comes as ?token= and is validated like the Authorization header."""
    from rest_framework_simplejwt.authentication import JWTAuthentication
    from rest_framework_simplejwt.exceptions import InvalidToken, TokenError

    auth = JWTAuthentication()
    try:
        validated = auth.get_validated_token(request.GET.get("token", ""))
        user = auth.get_user(validated)
    except (InvalidToken, TokenError):
        return HttpResponse(status=401)

    def events():
        since = timezone.now()
        deadline = time.monotonic() + 55  # the browser reconnects
        yield "retry: 3000\n\n"
        while time.monotonic() < deadline:
            changed = advisor_cases(user).filter(is_eval=False, updated_at__gt=since).exclude(status="intake")
            for case in changed:
                yield f"event: case\ndata: {json.dumps(CaseListSerializer(case).data, default=str)}\n\n"
            since = timezone.now()
            time.sleep(2)
            yield ": ping\n\n"

    resp = StreamingHttpResponse(events(), content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp
