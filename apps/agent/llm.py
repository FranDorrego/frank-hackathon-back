"""Anthropic client helpers. The harness owns retries (SDK retries are off for the agent loop) so
every retry is visible in the trace."""

from __future__ import annotations

import random
import time
from collections.abc import Iterator
from dataclasses import dataclass

import anthropic
from django.conf import settings

FALLBACK_BETA = "server-side-fallback-2026-07-01"

_client: anthropic.Anthropic | None = None


def get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(
            api_key=settings.ANTHROPIC_API_KEY or None,
            max_retries=0,
            timeout=settings.ANTHROPIC_TIMEOUT_S,
        )
    return _client


def is_retryable(exc: Exception) -> bool:
    if isinstance(exc, anthropic.APIConnectionError):  # includes timeouts
        return True
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500
    return False


def backoff_seconds(attempt: int, exc: Exception | None = None) -> float:
    retry_after = None
    if isinstance(exc, anthropic.APIStatusError) and exc.response is not None:
        retry_after = exc.response.headers.get("retry-after")
    if retry_after:
        try:
            return min(float(retry_after), 20.0)
        except ValueError:
            pass
    return min(1.0 * (2**attempt), 16.0) + random.uniform(0, 0.5)


@dataclass
class CallResult:
    message: object
    latency_ms: int


def stream_message(
    *,
    system: list[dict],
    messages: list[dict],
    tools: list[dict],
    model: str | None = None,
    effort: str | None = None,
    tool_choice: dict | None = None,
) -> Iterator[tuple[str, object]]:
    """One streamed Messages API call, as a generator: yields ("text", delta) and finally
    ("final", CallResult). Raises SDK errors to the caller (which retries)."""
    client = get_client()
    params = dict(
        model=model or settings.ANTHROPIC_MODEL,
        max_tokens=settings.ANTHROPIC_MAX_TOKENS,
        system=system,
        messages=messages,
        tools=tools,
        tool_choice=tool_choice or {"type": "auto"},
        output_config={"effort": effort or settings.ANTHROPIC_EFFORT},
        cache_control={"type": "ephemeral"},
    )
    t0 = time.monotonic()
    if settings.ANTHROPIC_FALLBACKS:
        ctx = client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks=settings.ANTHROPIC_FALLBACKS, **params)
    else:
        ctx = client.messages.stream(**params)
    with ctx as stream:
        for text in stream.text_stream:
            yield "text", text
        final = stream.get_final_message()
    yield "final", CallResult(message=final, latency_ms=int((time.monotonic() - t0) * 1000))


def complete_text(*, system: str, user: str, max_tokens: int = 2000, model: str | None = None, effort: str = "low") -> str:
    """Single non-agentic call (advisor RAG answers, summaries, judges). SDK retries on."""
    client = get_client().with_options(max_retries=3)
    resp = client.messages.create(
        model=model or settings.ANTHROPIC_MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort},
    )
    if resp.stop_reason == "refusal":
        return ""
    return "".join(b.text for b in resp.content if b.type == "text").strip()
