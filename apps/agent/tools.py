"""Tool implementations. Each receives a ToolContext built on the server from the chat session:
the case and its client. No tool takes an id from the model."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from django.utils import timezone

from apps.rag.client import RagError
from apps.rag.services import query_client

from .schema import missing_fields, normalize

log = logging.getLogger(__name__)


@dataclass
class ToolContext:
    case: object
    events: list = field(default_factory=list)  # UI events emitted by tools (upload request, case created)


class ToolError(Exception):
    """Returned to the model as an is_error tool_result so it can correct itself."""


def consultar_poliza(ctx: ToolContext, pregunta: str) -> dict:
    case = ctx.case
    client = case.client  # resolved from the session, never from the model
    try:
        fragments = query_client(client, pregunta, top_k=4)
    except RagError as exc:
        raise ToolError(f"policy search unavailable: {exc}") from exc
    results = []
    for f in fragments:
        results.append({"documento": f.source, "clausulas": f.clauses, "texto": f.text[:1200]})
        for clause in f.clauses:
            if not any(c.get("clause") == clause for c in case.retrieved_clauses):
                case.retrieved_clauses.append({"clause": clause, "source": f.source, "question": pregunta[:200]})
    case.save(update_fields=["retrieved_clauses", "updated_at"])
    if not results:
        return {"resultados": [], "nota": "Nothing found in the client's policy for this question."}
    return {"resultados": results}


def guardar_dato_caso(ctx: ToolContext, campo: str, valor: str) -> dict:
    case = ctx.case
    value, error = normalize(campo, valor)
    if error:
        raise ToolError(error)
    data = dict(case.data or {})
    data[campo] = value
    case.data = data
    if campo == "tipo_sinistro":
        case.type = value
        contract = case.client.contracts.filter(type=value).first()
        if contract:
            case.contract = contract
    case.missing_fields = missing_fields(data)
    case.save()
    return {"guardado": {campo: value}, "campos_em_falta": case.missing_fields}


def pedir_documento(ctx: ToolContext, tipo: str, motivo: str) -> dict:
    case = ctx.case
    case.requested_documents = [*case.requested_documents, {"tipo": tipo, "motivo": motivo, "at": timezone.now().isoformat()}]
    case.save(update_fields=["requested_documents", "updated_at"])
    ctx.events.append({"type": "request_upload", "kind": tipo, "reason": motivo})
    return {"ok": True, "nota": "The client now sees an upload button. Continue the conversation; do not wait."}


def crear_caso(ctx: ToolContext, resumen: str, urgencia: str, confirmado_pelo_cliente: bool) -> dict:
    case = ctx.case
    if case.status != "intake":
        raise ToolError(f"case already {case.status} ({case.reference})")
    missing = missing_fields(case.data or {})
    if missing:
        raise ToolError(f"cannot create the case yet, missing required fields: {missing}")
    if not confirmado_pelo_cliente:
        raise ToolError("the client has not confirmed the summary yet: show it and ask for confirmation")
    case.summary = resumen.strip()
    case.urgency = urgencia if urgencia in ("low", "normal", "high") else "normal"
    case.status = "ready_for_advisor"
    case.missing_fields = []
    case.intake_finished_at = timezone.now()
    case.save()
    ctx.events.append({"type": "case_created", "case_id": case.id, "reference": case.reference})
    from apps.channels.n8n import emit_case_event

    emit_case_event(case, "case.created")
    return {"ok": True, "numero_caso": case.reference}


def escalar_a_asesor(ctx: ToolContext, motivo: str, urgencia: str) -> dict:
    case = ctx.case
    case.escalation_reason = motivo.strip()
    case.urgency = "high" if urgencia == "high" else "normal"
    if not case.summary:
        case.summary = motivo.strip()
    case.status = "escalated"
    case.missing_fields = missing_fields(case.data or {})
    case.intake_finished_at = case.intake_finished_at or timezone.now()
    case.save()
    ctx.events.append({"type": "escalated", "case_id": case.id, "reference": case.reference, "urgency": case.urgency})
    from apps.channels.n8n import emit_case_event

    emit_case_event(case, "case.escalated")
    return {"ok": True, "numero_caso": case.reference, "nota": "Advisor notified. Tell the client they will be contacted."}


REGISTRY = {
    "consultar_poliza": consultar_poliza,
    "guardar_dato_caso": guardar_dato_caso,
    "pedir_documento": pedir_documento,
    "crear_caso": crear_caso,
    "escalar_a_asesor": escalar_a_asesor,
}


def run_tool(ctx: ToolContext, name: str, payload: dict) -> tuple[dict, bool]:
    """Returns (result, is_error). Unknown tools and bad input are returned to the model."""
    fn = REGISTRY.get(name)
    if fn is None:
        return {"error": f"unknown tool {name}"}, True
    if not isinstance(payload, dict):
        return {"error": "tool input must be an object"}, True
    try:
        return fn(ctx, **payload), False
    except ToolError as exc:
        return {"error": str(exc)}, True
    except TypeError as exc:
        return {"error": f"invalid arguments: {exc}"}, True
    except Exception as exc:  # noqa: BLE001 - tool failures must not crash the turn
        log.exception("tool %s crashed", name)
        return {"error": f"internal error in {name}: {type(exc).__name__}"}, True
