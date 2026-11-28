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
    r"n[aã]o est[aá] cobert[oa]|is not covered|não tem direito|you are not entitled|"
    r"(ap[oó]lice|seguro) n[aã]o (o |a |os |as |lhe )?cobre|n[aã]o (o |a |os |as )?cobre|"
    r"n[aã]o (h[aá]|encontro) (nenhuma )?forma de (o |a )?cobrir|(policy|insurance) (does not|doesn't) cover)",
    re.IGNORECASE,
)

STATE_TAG = re.compile(r"</?\s*estado_do_caso[^>]*>", re.IGNORECASE)


def sanitize_client_text(text: str) -> str:
    return STATE_TAG.sub("", text or "").strip()[:4000]


NEGATED = re.compile(
    r"\b(ningu[eé]m|sem|n[aã]o h[aá]|n[aã]o houve|nobody|no one|no-one|not|without|no)\b(\W+\w+){0,3}?\W+"
    r"(ferid[oa]s?|magoad[oa]s?|injur(ed|y|ies)|hurt)",
    re.IGNORECASE,
)


def emergency_flag(text: str) -> bool:
    """Keyword flag before the model. Plain negations ("ninguém ficou ferido") are removed first."""
    return bool(EMERGENCY.search(NEGATED.sub(" ", text or "")))


CONDITIONAL = re.compile(r"\b(whether|if|se|caso|confirm\w*)\b[^.!?\n]{0,60}$", re.IGNORECASE)


def promise_violation(text: str) -> str | None:
    """First coverage promise/denial in the text. Conditional phrasing such as "your advisor will
    confirm whether this is covered" / "confirma se está coberto" is not a promise."""
    text = text or ""
    for m in PROMISE.finditer(text):
        before = text[max(0, m.start() - 80): m.start()]
        if CONDITIONAL.search(before):
            continue
        return m.group(0)
    return None


REWRITE_INSTRUCTION = (
    "Your previous reply to the client contained a definitive statement about coverage or an amount ('{span}'). "
    "That is not allowed: only the advisor confirms coverage. Rewrite the SAME reply in the same language, keeping "
    "the clause references and the questions, but phrase policy information as what the policy text says and add "
    "that the advisor will confirm. Output only the rewritten reply."
)
