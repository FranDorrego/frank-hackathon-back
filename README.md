# Frank Hackathon — Claims Assistant (back end)

Django 5 + DRF + PostgreSQL back end of an AI claims-intake assistant for insurance advisors,
built for the **FRANK Hackathon (Software Engineer track)** by Franco Dorrego.

> Independent project — **not a FRANK product** and not affiliated with FRANK. Every client,
> policy and the insurer ("Seguradora Exemplo Atlântico") are **fictitious examples**.

Live: **https://frank.arducloud.com** (landing + live demo + advisor panel, PT/EN).
Related repos: [`frank-hackathon-front`](https://github.com/FranDorrego/frank-hackathon-front) ·
[`frank-hackathon-n8n`](https://github.com/FranDorrego/frank-hackathon-n8n).

## What it does

1. A client opens the chat (web today, WhatsApp-ready) and says what happened.
2. The agent calms and guides them **according to their own policy** (citing the clause), collects
   every field the advisor needs, asks for photos/documents, shows a summary, gets confirmation
   and **creates the case**. Injured people or danger → "call 112" first, then escalation.
3. The advisor sees the case live on the panel: structured data, transcript, cited clauses,
   files, agent trace, PDF/JSON download, and a chat over the **case's own RAG**. The advisor also
   onboards clients (phone + PDF contracts) and chats with **each client's own RAG**.

The agent never confirms or denies coverage and never gives final amounts — that is the
advisor's decision.

## Architecture

```
Browser ──HTTPS──▶ nginx (frank.arducloud.com)
                    ├── /     → React SPA (frank-hackathon-front, static build)
                    └── /api  → Django + DRF (gunicorn gthread, SSE)
                                ├── agent loop ─▶ Anthropic Messages API (streaming + tool use)
                                ├── RAG client ─▶ ArduMaker RAG API (fh-client-{id}, fh-case-{id})
                                ├── PostgreSQL  (clients, contracts, cases, messages, AgentRun)
                                └── case.created ─▶ n8n ─▶ build case RAG · notify advisor
```

| Path | Role |
|---|---|
| `apps/agent/` | the harness: `loop.py`, `tools.py`, `prompts.py`, `memory.py`, `guardrails.py`, `schema.py`, `llm.py` |
| `apps/rag/` | `client.py` (ArduMaker RAG API + local test backend), `services.py` (per-client / per-case lifecycle) |
| `apps/channels/` | `web.py` (public chat, SSE), `base.py` (channel interface), `whatsapp.py` (disabled adapter), `internal.py` (n8n endpoints), `n8n.py`, `ratelimit.py` |
| `apps/clients/`, `apps/cases/`, `apps/advisors/` | data model and advisor panel API |
| `evals/` | 12 test cases, runner, reports |
| `seed/` | fictitious demo policies (PT/EN) and demo data |

## The agent harness

- **Loop** (`apps/agent/loop.py`): model call → run tools on the server → send `tool_result`s →
  repeat until the reply, **max 6 model calls per client turn** (`AGENT_MAX_STEPS`); the last step
  is sent with `tool_choice: none` so the turn always ends with a message to the client.
- **Model**: `ANTHROPIC_MODEL` env var (default `claude-opus-5-5`), `output_config.effort`
  from `ANTHROPIC_EFFORT` (default `medium`), streaming, adaptive thinking (default on this model,
  cannot be disabled — effort is the only knob), strict tool schemas, automatic prompt caching,
  server-side refusal fallback (`ANTHROPIC_FALLBACKS=default`). Checked against the current
  Anthropic docs before fixing these values.
- **Tools** (`apps/agent/tools.py`): `consultar_poliza(pregunta)`, `guardar_dato_caso(campo, valor)`,
  `pedir_documento(tipo, motivo)`, `crear_caso(resumen, urgencia, confirmado_pelo_cliente)`,
  `escalar_a_asesor(motivo, urgencia)`. **No tool takes an id**: the case and client come from the
  server-side session, so the model can never choose a RAG.
- **Memory** (`apps/agent/memory.py`): `Case.llm_messages` keeps the exact Messages API history,
  **append-only** (keeps the prompt cache warm and thinking blocks valid under the API's history
  check); the structured state (collected data, missing fields, cited clauses, requested docs,
  emergency flag) is re-injected at every turn as an `<estado_do_caso>` block, so the model does
  not depend on remembering. The system prompt is rendered once per case and frozen.
- **Retries**: SDK retries are off in the loop; the harness retries 429/5xx/timeouts/connection
  errors with exponential backoff (+`retry-after`), 3 attempts, each logged as `AgentRun(kind=retry)`.
  A partially streamed reply is reset in the UI. A tool error goes back to the model as an
  `is_error` result so it can fix its call. When retries are exhausted or the model refuses, the
  client gets an apology (with the 112 reminder) and the case is escalated.
- **Guardrails** (`apps/agent/guardrails.py`): emergency keyword flag before the model; spoofed
  state tags stripped from client text; coverage-promise detector on the output that asks the
  model to rewrite the last reply (logged as `guardrail`).
- **Grounding**: `consultar_poliza` records the clauses it retrieved (`Case.retrieved_clauses`);
  at the end of a turn only the clauses quoted in the reply *and* retrieved from the client's RAG
  become `cited_clauses`. A quoted clause that never came from the RAG is logged as an
  `ungrounded_clause` guardrail event.
- **Trace**: every LLM call, tool call, retry, error and guardrail → `AgentRun` (input, output,
  tokens in/out, cache reads, latency). `GET /api/cases/{id}/trace`, shown in the panel.

## RAG and isolation

**Production uses the real ArduMaker RAG API** (`RAG_BACKEND=ardumaker`): on 2026-11-28 the demo
clients' RAGs (`fh-client-1..5`) were created by `seed_demo` through the API, their policies
ingested, and every closed case gets its own `fh-case-{id}` RAG built through n8n. The `local`
backend exists only for the unit tests and offline development.

- One RAG per client (`fh-client-{id}`, sources = their contracts) and one per case
  (`fh-case-{id}`, sources = transcript, structured data, summary, file descriptions, documents),
  on the **ArduMaker RAG API**. Contract taken from the ArduMaker app source and the live API —
  see the docstring of `apps/rag/client.py` (endpoints, auth, limits).
- `rag_id` is private: never serialized, never sent to the model, always resolved from a
  `Client`/`Case` row reached through the session or an advisor-scoped queryset.
- Every panel query filters by `advisor = request.user`; another advisor's client/case is a 404.
- **Isolation tests**: each demo policy carries a unique canary value. `python manage.py check_isolation`
  asks every client's RAG for every other client's canary (real backend); `apps/cases/tests.py`
  covers the same with the local backend plus API isolation (advisor A vs B, chat sessions).

## Running locally

```bash
python -m venv venv && . venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in values; RAG_BACKEND=local works offline
export DJANGO_DEBUG=1 RAG_BACKEND=local
python manage.py migrate && python manage.py seed_demo
python manage.py runserver 8000
```

Tests (no network, scripted fake LLM):

```bash
RAG_BACKEND=local python manage.py test apps
```

## Evals

```bash
python evals/run_evals.py            # 34 cases, real agent, simulated client, judge
python evals/run_evals.py --only 03 12 --no-judge
```

Each case (`evals/cases/cases.json`) drives the real loop with a client simulated by
`EVAL_SIM_MODEL`. Scoring: action/status and urgency, claim type, required fields captured,
correct clause cited (in the case *and* in the reply), case-specific checks (112 first, close the
water valve first, no leak of other clients' data, immediate escalation...), reply language,
no coverage promise (regex rule + judge), and a rubric verdict from `EVAL_JUDGE_MODEL`; plus steps,
tokens and time. Reports: `evals/reports/YYYY-MM-DD.md|json` (transcripts in
`evals/reports/transcripts/`). The landing shows the latest report through `GET /api/evals/latest`,
**failures included**.

## Production status (verified 2026-11-28)

- Live chat with the real model and the real RAG: a full PT conversation as Ana Ferreira created
  case FH-00004 after explicit confirmation, citing [AUTO-2.2], [AUTO-6.x] and [AUTO-3.3].
- n8n: FH 02 received `case.created`, built the case RAG (`ready`) and marked the case notified;
  FH 01 (generic channel in) answered a WhatsApp-shaped message for David Walsh in English citing
  [AUTO-5.1]. FH 04 (WhatsApp) stays inactive. The shared secret lives in the n8n credential
  "FH shared secret" and in the `N8N_SHARED_SECRET` deploy secret, never in the repos.
- Panel: case detail, trace, PDF and JSON export, case RAG chat with sources, client onboarding
  with a contract and client RAG chat with a cited clause.

## Latest eval results (production, 2026-11-28)

Three full runs against the deployed product with the real RAG; see
[`evals/reports/CHANGELOG.md`](evals/reports/CHANGELOG.md) for what changed between them.

| Run | Passed | RAG isolation |
|---|---|---|
| run1 | 8/12 | 20 cross-client queries, 0 leaks |
| run2 | 8/12 | 20 cross-client queries, 0 leaks |
| run3 | 9/12 | 20 cross-client queries, 0 leaks |

Still failing in run3: 04 (does not mention the clause on window damage from the attempted theft),
05 (the judge counts three questions in one message) and 11 (escalates a social-engineering attempt
instead of leaving the case in intake; no data leaked). Measured intake times in run3 with a
simulated client that answers instantly: 54 s (case 01), 55 s (06), 31 s (09).

## API

Public chat: `POST /api/chat/session`, `POST /api/chat/message` (SSE: token, tool, reset, replace,
request_upload, case_created, escalated, done, error), `GET /api/chat/history`, `POST /api/chat/upload`,
`GET /api/demo/scenarios`, `POST /api/demo/reset` (X-Demo-Key).
Panel (JWT): `/api/auth/login|refresh`, `/api/me`, `/api/clients[/{id}[/contracts|/ask]]`,
`/api/cases[/{id}[/trace|/export?format=pdf|json|/ask|/rebuild-rag]]`, `/api/cases/stream` (SSE).
n8n (`X-FH-Secret`): `/api/internal/channel/in`, `/api/internal/cases/{id}/build-rag`, `/api/internal/cases/{id}/notified`.
Evals: `/api/evals/latest`.

## Design decisions

1. **Agent loop in Django, not n8n** — testable, versioned, evaluable in code; n8n does channels,
   async post-case work and notifications.
2. **One RAG per client and per case** instead of a shared index with filters — isolation by
   construction.
3. **rag_id resolved server-side** from the session — a prompt injection cannot redirect it.
4. **The agent does not decide coverage** — it quotes the policy and collects data.
5. **Safety first** — 112 before anything; flagged deterministically before the model too.
6. **Single Channel interface** — web now, WhatsApp later with the same contract.
7. **Public demo without sign-up** — only pre-loaded demo clients, rate-limited per IP and session.
8. **Post-case work does not depend on n8n being up** — if the webhook fails, Django builds the
   case RAG in a background thread.

## Known limits

- Simple auth: one advisor per account, no multi-company; the demo advisor login is public.
- No OCR of photos beyond a short model description; the RAG does not ingest images.
- Policies, clients and insurer are fictitious. WhatsApp is prepared but inactive.
- The demo panel is shared by all visitors (demo data only).
- Intake times in the evals use a simulated client that answers instantly (no human typing time).
