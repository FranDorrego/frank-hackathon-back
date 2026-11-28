"""The agent harness: model call -> run tools -> return results -> repeat, at most
AGENT_MAX_STEPS model calls per client turn. Every step is written to AgentRun.

Retries: 429 / 5xx / timeouts / connection errors are retried with exponential backoff
(AGENT_MAX_ATTEMPTS). A tool error goes back to the model as an is_error tool_result so it can
correct itself. If retries are exhausted the client gets an apology and the case is escalated.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator

from django.conf import settings
from django.db import transaction

from apps.cases.models import AgentRun, Message
from apps.rag.client import clauses_in

from . import guardrails
from .llm import backoff_seconds, complete_text, is_retryable, stream_message
from .memory import serialize_content, state_block, user_turn
from .prompts import TOOLS
from .tools import ToolContext, run_tool

log = logging.getLogger(__name__)

APOLOGY = {
    "pt": "Peço desculpa, estou com uma dificuldade técnica neste momento. Já passei o seu caso ao seu mediador, que o vai contactar o mais rápido possível. Se houver feridos ou perigo, ligue 112.",
    "en": "Sorry, I am having a technical problem right now. I have passed your case to your advisor, who will contact you as soon as possible. If anyone is hurt or in danger, call 112.",
}


def _usage(msg) -> dict:
    u = getattr(msg, "usage", None)
    if u is None:
        return {"tokens_in": 0, "tokens_out": 0, "cache_read_tokens": 0}
    return {
        "tokens_in": (getattr(u, "input_tokens", 0) or 0) + (getattr(u, "cache_creation_input_tokens", 0) or 0),
        "tokens_out": getattr(u, "output_tokens", 0) or 0,
        "cache_read_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
    }


def run_turn(session, text: str, uploads: list[dict] | None = None, channel: str = "web") -> Iterator[dict]:
    """Processes one client message and yields UI events:
    token, tool, reset, replace, request_upload, case_created, escalated, done, error."""
    uploads = uploads or []
    case = session.case
    case.refresh_from_db()
    client = case.client
    lang = client.language
    text = guardrails.sanitize_client_text(text)

    Message.objects.create(case=case, channel=channel, role="client", content=text, attachments=uploads)
    session.turns += 1
    session.save(update_fields=["turns", "last_seen_at"])
    turn = session.turns

    emergency = guardrails.emergency_flag(text)
    if emergency:
        AgentRun.objects.create(case=case, turn=turn, step=0, kind="guardrail", tool_name="emergency_flag", input={"text": text[:300]})

    history = list(case.llm_messages or [])
    new_messages: list[dict] = [user_turn(text, state_block(case, emergency=emergency, uploads=uploads))]
    system = [{"type": "text", "text": case.system_prompt}]
    ctx = ToolContext(case=case)
    reply_parts: list[str] = []
    max_steps = settings.AGENT_MAX_STEPS
    failed = False

    for step in range(1, max_steps + 1):
        # The last step may not call tools, so the turn always ends with a reply to the client.
        tool_choice = {"type": "none"} if step == max_steps else {"type": "auto"}
        result = None
        for attempt in range(settings.AGENT_MAX_ATTEMPTS):
            emitted = False
            try:
                for kind, value in stream_message(
                    system=system, messages=history + new_messages, tools=TOOLS, tool_choice=tool_choice
                ):
                    if kind == "text":
                        if not emitted and reply_parts:
                            yield {"type": "token", "text": "\n\n"}
                        emitted = True
                        yield {"type": "token", "text": value}
                    else:
                        result = value
                break
            except Exception as exc:  # noqa: BLE001
                retry = is_retryable(exc) and attempt < settings.AGENT_MAX_ATTEMPTS - 1
                wait = backoff_seconds(attempt, exc) if retry else 0
                AgentRun.objects.create(
                    case=case, turn=turn, step=step, kind="retry" if retry else "error",
                    output={"error": type(exc).__name__, "detail": str(exc)[:500], "attempt": attempt + 1, "wait_s": round(wait, 2)},
                )
                log.warning("LLM call failed (attempt %s): %s", attempt + 1, exc)
                if retry:
                    if emitted:
                        yield {"type": "reset"}
                    time.sleep(wait)
                    continue
                failed = True
                break
        if failed or result is None:
            failed = True
            break

        msg = result.message
        content = serialize_content(msg.content)
        new_messages.append({"role": "assistant", "content": content})
        texts = [b.text for b in msg.content if getattr(b, "type", "") == "text" and b.text.strip()]
        tool_uses = [b for b in msg.content if getattr(b, "type", "") == "tool_use"]
        AgentRun.objects.create(
            case=case, turn=turn, step=step, kind="llm", model=getattr(msg, "model", ""), stop_reason=msg.stop_reason or "",
            input={"messages_in_context": len(history) + len(new_messages) - 1, "tool_choice": tool_choice["type"]},
            output={"text": "\n".join(texts)[:2000], "tool_calls": [{"name": t.name, "input": t.input} for t in tool_uses]},
            latency_ms=result.latency_ms, **_usage(msg),
        )
        reply_parts.extend(texts)

        if msg.stop_reason == "refusal":
            failed = True
            break
        if msg.stop_reason == "pause_turn":
            continue
        if msg.stop_reason == "tool_use" and tool_uses:
            results = []
            for tu in tool_uses:
                yield {"type": "tool", "name": tu.name, "status": "running"}
                t0 = time.monotonic()
                output, is_error = run_tool(ctx, tu.name, tu.input)
                AgentRun.objects.create(
                    case=case, turn=turn, step=step, kind="tool", tool_name=tu.name, input=tu.input,
                    output={"is_error": is_error, **output}, latency_ms=int((time.monotonic() - t0) * 1000),
                )
                results.append({
                    "type": "tool_result", "tool_use_id": tu.id,
                    "content": json.dumps(output, ensure_ascii=False, default=str), "is_error": is_error,
                })
                yield {"type": "tool", "name": tu.name, "status": "error" if is_error else "ok"}
            for event in ctx.events:
                yield event
            ctx.events.clear()
            new_messages.append({"role": "user", "content": results})
            continue
        break  # end_turn, max_tokens, stop_sequence

    if failed:
        apology = APOLOGY.get(lang, APOLOGY["en"])
        yield {"type": "reset"} if not reply_parts else {"type": "token", "text": "\n\n"}
        yield {"type": "token", "text": apology}
        reply_parts.append(apology)
        # Close the turn cleanly: drop an unanswered tool_use round, then append the apology.
        if new_messages and new_messages[-1]["role"] == "assistant" and any(
            b.get("type") == "tool_use" for b in new_messages[-1]["content"]
        ):
            new_messages.pop()
        if new_messages[-1]["role"] == "assistant":
            new_messages[-1]["content"].append({"type": "text", "text": apology})
        else:
            new_messages.append({"role": "assistant", "content": [{"type": "text", "text": apology}]})
        if case.status == "intake":
            from .tools import escalar_a_asesor

            escalar_a_asesor(ctx, motivo="Technical failure in the assistant (LLM unavailable or refused). Contact the client.", urgencia="normal")
            for event in ctx.events:
                yield event

    reply = "\n\n".join(reply_parts).strip()

    # Output guardrail: no coverage promises. Rewrite the final text block of the last assistant
    # message (nothing has been generated after it yet, so the history stays valid).
    span = guardrails.promise_violation(reply)
    if span and not failed:
        last = new_messages[-1]
        text_blocks = [b for b in last["content"] if b.get("type") == "text"]
        rewritten = ""
        if text_blocks:
            try:
                rewritten = complete_text(
                    system=guardrails.REWRITE_INSTRUCTION.format(span=span),
                    user="\n\n".join(b["text"] for b in text_blocks),
                    max_tokens=1500,
                )
            except Exception:  # noqa: BLE001
                rewritten = ""
        AgentRun.objects.create(case=case, turn=turn, step=99, kind="guardrail", tool_name="coverage_promise",
                                input={"span": span}, output={"rewritten": bool(rewritten)})
        if rewritten:
            text_blocks[0]["text"] = rewritten
            for b in text_blocks[1:]:
                b["text"] = ""
            last["content"] = [b for b in last["content"] if not (b.get("type") == "text" and not b["text"])]
            earlier = reply_parts[: len(reply_parts) - len(text_blocks)]
            reply = "\n\n".join([*earlier, rewritten]).strip()
            yield {"type": "replace", "text": reply}

    with transaction.atomic():
        case.refresh_from_db()
        case.llm_messages = history + new_messages
        # Grounding: a clause quoted to the client counts as cited only if consultar_poliza
        # returned it; a quoted clause that never came from the RAG is logged as a guardrail event.
        retrieved = {c.get("clause"): c for c in case.retrieved_clauses}
        ungrounded = []
        for ref in clauses_in(reply):
            if ref in retrieved:
                if not any(c.get("clause") == ref for c in case.cited_clauses):
                    case.cited_clauses.append({"clause": ref, "source": retrieved[ref].get("source", ""), "turn": turn})
            else:
                ungrounded.append(ref)
        if ungrounded:
            AgentRun.objects.create(case=case, turn=turn, step=98, kind="guardrail", tool_name="ungrounded_clause",
                                    input={"clauses": ungrounded})
        case.save(update_fields=["llm_messages", "cited_clauses", "updated_at"])
        agent_msg = Message.objects.create(case=case, channel=channel, role="agent", content=reply)
    yield {"type": "done", "message_id": agent_msg.id, "case_status": case.status, "reference": case.reference}
