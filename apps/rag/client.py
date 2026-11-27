"""Thin wrapper around the ArduMaker RAG API, plus a local backend for tests.

Contract (taken from the ArduMaker web app source, `src/services/rags.ts`, and the live API):

- Auth: a personal ArduMaker API key (``amk_...``) with the ``rag`` section, scoped to the
  company, sent as ``Authorization: Bearer <key>``. Every call acts as that person.
- Envelope: ``{"success": bool, "menssage": str, "data": ...}`` (sic, "menssage").
- ``POST   /api/v1/rags/{company}/``                       create  {nombre, descripcion, idioma, visibilidad}
- ``DELETE /api/v1/rags/{company}/{rag}/``                 delete
- ``GET    /api/v1/rags/{company}/{rag}/fuentes/``         list sources (estado: pendiente|procesando|lista|error)
- ``POST   /api/v1/rags/{company}/{rag}/fuentes/``         JSON {tipo: "texto", texto, nombre} or multipart ``archivos``
- ``POST   /api/v1/rags/{company}/{rag}/consultar/``       {pregunta, modo: "fragmentos", top_k}
                                                           -> {fragmentos: [{texto, fuente, fuente_id, score}]}
- Limits: plan "Gratis" (no byte or daily-query cap at the time of writing); files up to 90 MB;
  text and audio formats only (no images or video).

Isolation: one RAG per client and one per case. Callers never pass a RAG id coming from the
model or the browser; ids are read from Client/Case rows resolved from the session or from an
advisor-scoped queryset.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

import httpx
from django.conf import settings

log = logging.getLogger(__name__)

CLAUSE_RE = re.compile(r"\[([A-Z]{2,6}-\d+(?:\.\d+)?)\]")


class RagError(Exception):
    pass


@dataclass
class Fragment:
    text: str
    source: str
    source_id: str = ""
    score: float | None = None
    clauses: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"text": self.text, "source": self.source, "score": self.score, "clauses": self.clauses}


def clauses_in(text: str) -> list[str]:
    seen: list[str] = []
    for ref in CLAUSE_RE.findall(text or ""):
        if ref not in seen:
            seen.append(ref)
    return seen


class ArduMakerRag:
    def __init__(self, base_url: str, api_key: str, company_id: int, timeout: float = 60.0):
        if not api_key:
            raise RagError("ARDUMAKER_RAG_API_KEY is not configured")
        self.company_id = company_id
        self.http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )

    # -- plumbing ---------------------------------------------------------------------------
    def _call(self, method: str, path: str, **kwargs):
        last: Exception | None = None
        for attempt in range(3):
            try:
                resp = self.http.request(method, f"/api/v1/rags/{self.company_id}{path}", **kwargs)
            except httpx.TransportError as exc:
                last = exc
                time.sleep(1.5 * (2**attempt))
                continue
            if resp.status_code in (429, 502, 503, 504):
                last = RagError(f"HTTP {resp.status_code}")
                time.sleep(1.5 * (2**attempt))
                continue
            try:
                body = resp.json()
            except ValueError as exc:
                raise RagError(f"HTTP {resp.status_code}: non-JSON response") from exc
            if resp.status_code >= 400 or not body.get("success", False):
                raise RagError(f"HTTP {resp.status_code}: {body.get('menssage') or body.get('message')}")
            return body.get("data")
        raise RagError(f"RAG API unavailable after retries: {last}")

    # -- API --------------------------------------------------------------------------------
    def create(self, name: str, description: str, language: str) -> str:
        data = self._call(
            "POST",
            "/",
            json={"nombre": name, "descripcion": description, "idioma": language, "visibilidad": "limitado"},
        )
        return str(data["id"])

    def delete(self, rag_id: str) -> None:
        self._call("DELETE", f"/{rag_id}/")

    def add_text(self, rag_id: str, name: str, text: str) -> str:
        data = self._call("POST", f"/{rag_id}/fuentes/", json={"tipo": "texto", "texto": text, "nombre": name})
        return str(_first(data).get("id", ""))

    def add_file(self, rag_id: str, filename: str, content: bytes, mime: str) -> str:
        data = self._call("POST", f"/{rag_id}/fuentes/", files={"archivos": (filename, content, mime)})
        return str(_first(data).get("id", ""))

    def sources(self, rag_id: str) -> list[dict]:
        return self._call("GET", f"/{rag_id}/fuentes/") or []

    def wait_ready(self, rag_id: str, timeout_s: float = 180) -> dict:
        deadline = time.monotonic() + timeout_s
        states: dict[str, int] = {}
        while time.monotonic() < deadline:
            items = self.sources(rag_id)
            states = {}
            for item in items:
                states[item.get("estado", "?")] = states.get(item.get("estado", "?"), 0) + 1
            if items and all(i.get("estado") in ("lista", "error") for i in items):
                return states
            time.sleep(3)
        return states

    def query(self, rag_id: str, question: str, top_k: int = 5) -> list[Fragment]:
        data = self._call(
            "POST", f"/{rag_id}/consultar/", json={"pregunta": question, "modo": "fragmentos", "top_k": top_k}
        )
        out = []
        for frag in (data or {}).get("fragmentos") or []:
            text = frag.get("texto", "")
            out.append(
                Fragment(
                    text=text,
                    source=frag.get("fuente", ""),
                    source_id=str(frag.get("fuente_id") or ""),
                    score=frag.get("score"),
                    clauses=clauses_in(text),
                )
            )
        return out


def _first(data):
    if isinstance(data, list):
        return data[0] if data else {}
    return data or {}


class LocalRag:
    """Keyword index stored in the database. Same interface, same isolation rule."""

    def create(self, name: str, description: str, language: str) -> str:
        from .models import LocalRag as Row

        row, _ = Row.objects.get_or_create(name=name)
        return str(row.id)

    def delete(self, rag_id: str) -> None:
        from .models import LocalRag as Row

        Row.objects.filter(id=rag_id).delete()

    def _chunks(self, text: str) -> list[str]:
        parts = [p.strip() for p in re.split(r"\n\s*\n|\n(?=\[[A-Z]{2,6}-\d)", text) if p.strip()]
        return parts or [text]

    def add_text(self, rag_id: str, name: str, text: str) -> str:
        from .models import LocalChunk

        for chunk in self._chunks(text):
            LocalChunk.objects.create(rag_id=rag_id, source_name=name, source_id=name, text=chunk)
        return name

    def add_file(self, rag_id: str, filename: str, content: bytes, mime: str) -> str:
        if filename.lower().endswith(".pdf"):
            text = _pdf_text(content)
        else:
            text = content.decode("utf-8", errors="ignore")
        return self.add_text(rag_id, filename, text)

    def sources(self, rag_id: str) -> list[dict]:
        from .models import LocalChunk

        names = LocalChunk.objects.filter(rag_id=rag_id).values_list("source_name", flat=True).distinct()
        return [{"nombre": n, "estado": "lista"} for n in names]

    def wait_ready(self, rag_id: str, timeout_s: float = 0) -> dict:
        return {"lista": len(self.sources(rag_id))}

    def query(self, rag_id: str, question: str, top_k: int = 5) -> list[Fragment]:
        from .models import LocalChunk

        words = {w for w in re.findall(r"\w{3,}", question.lower())}
        scored = []
        for chunk in LocalChunk.objects.filter(rag_id=rag_id):
            tokens = re.findall(r"\w{3,}", chunk.text.lower())
            score = len(words & set(tokens)) + 0.01 * sum(1 for t in tokens if t in words)
            if score:
                scored.append((score, chunk))
        scored.sort(key=lambda x: -x[0])
        return [
            Fragment(text=c.text, source=c.source_name, source_id=c.source_id, score=float(s), clauses=clauses_in(c.text))
            for s, c in scored[:top_k]
        ]


def _pdf_text(content: bytes) -> str:
    try:
        import io

        from pypdf import PdfReader

        return "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(content)).pages)
    except Exception:  # pragma: no cover - optional dependency
        return ""


_backend = None


def get_rag():
    global _backend
    if _backend is None:
        if settings.RAG_BACKEND == "local":
            _backend = LocalRag()
        else:
            _backend = ArduMakerRag(
                settings.ARDUMAKER_RAG_API_URL, settings.ARDUMAKER_RAG_API_KEY, settings.ARDUMAKER_COMPANY_ID
            )
    return _backend


def reset_backend() -> None:
    global _backend
    _backend = None
