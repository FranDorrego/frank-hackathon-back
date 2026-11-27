"""Agent memory.

Two layers:
- Conversation: Case.llm_messages holds the exact Messages API history and is append-only
  (no edits, no deletions), which keeps the prompt cache warm and keeps thinking blocks valid
  under the API's history check.
- Structured state: Case.data / missing_fields / cited_clauses. It is re-injected at every turn as
  an <estado_do_caso> block appended to the new user message, so the model never has to
  "remember" what was already collected.
"""

from __future__ import annotations

import json

from .schema import missing_fields


def state_block(case, *, emergency: bool, uploads: list[dict]) -> str:
    state = {
        "estado": case.status,
        "numero_caso": case.reference,
        "tipo_sinistro": case.data.get("tipo_sinistro"),
        "dados_guardados": case.data,
        "campos_em_falta": missing_fields(case.data or {}),
        "clausulas_ja_citadas": [c.get("clause") for c in case.cited_clauses],
        "documentos_pedidos": [d.get("motivo") for d in case.requested_documents],
        "anexos_recebidos_neste_turno": uploads,
    }
    if emergency:
        state["ALERTA"] = "Possible injury or danger in the client's message: tell them to call 112 first, then escalate with urgencia=high."
    if case.status != "intake":
        state["nota"] = "The case was already handed to the advisor. Answer briefly; do not create another case."
    return "<estado_do_caso>\n" + json.dumps(state, ensure_ascii=False, default=str) + "\n</estado_do_caso>"


def user_turn(text: str, state: str) -> dict:
    return {"role": "user", "content": [{"type": "text", "text": text or "(sem texto)"}, {"type": "text", "text": state}]}


def serialize_content(blocks) -> list[dict]:
    """Assistant content as plain dicts to send back unchanged on the next request."""
    dumped = [b.model_dump(mode="json", exclude_none=True) if hasattr(b, "model_dump") else dict(b) for b in blocks]
    # After a mid-output server-side fallback, model-internal blocks before the last `fallback`
    # boundary are not echoed (text and the boundary block itself are).
    last_fb = max((i for i, b in enumerate(dumped) if b.get("type") == "fallback"), default=-1)
    out = []
    for i, b in enumerate(dumped):
        if i < last_fb and b.get("type") in ("thinking", "redacted_thinking", "tool_use"):
            continue
        b.pop("parsed_output", None)
        out.append(b)
    return out
