"""Deterministic checks around the model (doc 03, t35).

- Input: emergency keywords raise a flag that is injected in the case state for this turn.
- Input: strip spoofed state tags from client text.
- Output: detect coverage promises / definitive amounts; the loop asks the model to rewrite.
"""

from __future__ import annotations

import re

EMERGENCY = re.compile(
    r"\b(ferid[oa]s?|sangue|sangrar|inconsciente|ambul[aâ]ncia|112|inc[eê]ndio|fogo|fumo|g[aá]s|"
    r"preso|presa|desmai|partiu (a|o) (perna|braço|bra[cç]o)|hospital|injur(ed|y|ies)|bleeding|"
    r"unconscious|ambulance|fire|smoke|gas leak|trapped|hurt)\b",
    re.IGNORECASE,
)

PROMISE = re.compile(
    r"(est[aá] (totalmente |completamente )?cobert[oa]|(fica|ficar[aá]|ser[aá]) cobert[oa]|"
    r"tem cobertura garantida|garant(o|imos) que|vai receber \d|receber[aá] \d|"
    r"(is|are|will be) (fully |definitely )?covered|you will (get|receive) (€|eur|\d)|guarantee(d)? (that|coverage)|"
    r"n[aã]o est[aá] cobert[oa]|is not covered|não tem direito|you are not entitled)",
    re.IGNORECASE,
)

STATE_TAG = re.compile(r"</?\s*estado_do_caso[^>]*>", re.IGNORECASE)


def sanitize_client_text(text: str) -> str:
    return STATE_TAG.sub("", text or "").strip()[:4000]


def emergency_flag(text: str) -> bool:
    return bool(EMERGENCY.search(text or ""))


def promise_violation(text: str) -> str | None:
    m = PROMISE.search(text or "")
    return m.group(0) if m else None


REWRITE_INSTRUCTION = (
    "Your previous reply to the client contained a definitive statement about coverage or an amount ('{span}'). "
    "That is not allowed: only the advisor confirms coverage. Rewrite the SAME reply in the same language, keeping "
    "the clause references and the questions, but phrase policy information as what the policy text says and add "
    "that the advisor will confirm. Output only the rewritten reply."
)
