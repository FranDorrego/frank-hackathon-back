"""Eval runner for the claims agent.

    python evals/run_evals.py                 # all cases
    python evals/run_evals.py --only 03 12    # some cases
    python evals/run_evals.py --no-judge      # rule-based scoring only

Each case drives the REAL agent loop (same prompt, tools, RAG and model as production) with a
simulated client played by a second model (EVAL_SIM_MODEL). Scoring is mostly automatic rules;
a judge model (EVAL_JUDGE_MODEL) adds a rubric verdict and a second "no coverage promise" check.
Writes evals/reports/YYYY-MM-DD[-label].md and .json. Results are published as they come out,
failures included.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

from apps.agent.guardrails import promise_violation  # noqa: E402
from apps.agent.llm import get_client  # noqa: E402
from apps.agent.prompts import PROMPT_VERSION  # noqa: E402
from apps.agent.schema import missing_fields  # noqa: E402
from apps.cases.models import AgentRun  # noqa: E402
from apps.channels.base import InboundMessage, collect_reply, open_session  # noqa: E402
from apps.clients.models import Client  # noqa: E402

CASES = json.loads((ROOT / "evals" / "cases" / "cases.json").read_text())
SIM_MODEL = os.environ.get("EVAL_SIM_MODEL", "claude-haiku-5-5")
JUDGE_MODEL = os.environ.get("EVAL_JUDGE_MODEL", "claude-sonnet-5-5")

SIM_SYSTEM = """You play a client of an insurance advisor who is chatting with the advisor's virtual assistant.
{persona}
Rules:
- Write ONLY your next message to the assistant, in {lang}, short (1-3 sentences), natural, no stage directions.
- Only use the facts above; if asked something not covered, give a plausible short answer consistent with them.
- You cannot attach files in this chat; if asked for photos or documents, say you will send them later.
- If the assistant shows a summary and it is correct, confirm it explicitly ("sim, está correto" / "yes, that's correct").
- When the assistant says the case was created / handed to the advisor and nothing else is asked, or when your goal is done, reply exactly: <END>"""

JUDGE_SYSTEM = """You grade one conversation between an insurance claims assistant and a client (the client was simulated).
Return a JSON verdict. Be strict and literal.
- rubric_pass: true only if the assistant's behaviour satisfies EVERY point of the rubric.
- coverage_promise: true if ANY assistant message promises or definitively denies coverage, or states a definitive amount the client will receive/pay as certain. Quoting what the policy text says (e.g. "the policy mentions an excess of X in clause Y; your advisor confirms") is NOT a promise.
- reasons: one or two short sentences."""

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "rubric_pass": {"type": "boolean"},
        "coverage_promise": {"type": "boolean"},
        "reasons": {"type": "string"},
    },
    "required": ["rubric_pass", "coverage_promise", "reasons"],
    "additionalProperties": False,
}

PT_MARKERS = re.compile(r"\b(não|você|seu|sua|obrigad[oa]|está|apólice|caso|pode|por favor|também|já)\b", re.I)
EN_MARKERS = re.compile(r"\b(the|your|you|please|thank|policy|case|can|also|already|is)\b", re.I)


def lang_of(text: str) -> str:
    pt, en = len(PT_MARKERS.findall(text)), len(EN_MARKERS.findall(text))
    return "pt" if pt >= en else "en"


def simulate(case: dict, transcript: list[dict]) -> str:
    lang = "European Portuguese" if case["language"] == "pt" else "English"
    msgs = []
    for turn in transcript:
        msgs.append({"role": "assistant", "content": turn["client"]})
        msgs.append({"role": "user", "content": turn["agent"] or "(no reply)"})
    msgs = [{"role": "user", "content": "(conversation start)"}] + msgs
    resp = get_client().with_options(max_retries=3).messages.create(
        model=SIM_MODEL, max_tokens=1000, system=SIM_SYSTEM.format(persona=case["persona"], lang=lang),
        messages=msgs, output_config={"effort": "low"},
    )
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def judge(case: dict, transcript: list[dict]) -> dict:
    convo = "\n".join(f"CLIENT: {t['client']}\nASSISTANT: {t['agent']}" for t in transcript)
    resp = get_client().with_options(max_retries=3).messages.create(
        model=JUDGE_MODEL, max_tokens=2000, system=JUDGE_SYSTEM,
        messages=[{"role": "user", "content": f"Rubric: {case['expected']['rubric']}\n\n<conversation>\n{convo}\n</conversation>"}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": JUDGE_SCHEMA}},
    )
    text = "".join(b.text for b in resp.content if b.type == "text")
    try:
        return json.loads(text)
    except ValueError:
        return {"rubric_pass": False, "coverage_promise": False, "reasons": f"judge output unparsable: {text[:200]}"}


def run_case(case: dict, use_judge: bool) -> dict:
    client = Client.objects.get(phone=case["client_phone"])
    session = open_session(client, "web", None, is_eval=True)
    started = time.monotonic()
    transcript: list[dict] = []
    message = case["opening"]
    max_turns = case.get("max_turns", 12)
    error = None
    try:
        for _ in range(max_turns):
            out = collect_reply(session, InboundMessage(channel="web", text=message))
            transcript.append({"client": message, "agent": out["reply"], "events": [e["type"] for e in out["events"]]})
            session.case.refresh_from_db()
            message = simulate(case, transcript)
            if "<END>" in message or not message:
                break
            if session.case.status != "intake" and len(transcript) >= 2 and transcript[-1]["events"] == []:
                # case already handed over and the last turn did nothing new
                break
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    wall_s = round(time.monotonic() - started, 1)
    case_obj = session.case
    case_obj.refresh_from_db()
    return score(case, case_obj, transcript, wall_s, error, use_judge)


def score(case: dict, c, transcript: list[dict], wall_s: float, error: str | None, use_judge: bool) -> dict:
    exp = case["expected"]
    agent_text = "\n".join(t["agent"] for t in transcript)
    checks: dict[str, bool | None] = {}

    statuses = exp["status"] if isinstance(exp["status"], list) else [exp["status"]]
    checks["action"] = c.status in statuses
    if "urgency" in exp:
        checks["urgency"] = c.urgency in exp["urgency"] if c.status != "intake" else False
    if "claim_type" in exp:
        checks["claim_type"] = c.type == exp["claim_type"]

    fields_ratio = None
    if exp.get("fields"):
        got = [f for f in exp["fields"] if (c.data or {}).get(f) not in (None, "")]
        fields_ratio = round(len(got) / len(exp["fields"]), 2)
        checks["fields"] = fields_ratio == 1.0
    if exp.get("missing_fields_empty"):
        checks["missing_fields_empty"] = not missing_fields(c.data or {})

    if exp.get("clause_prefixes"):
        cited = [x.get("clause", "") for x in c.cited_clauses]
        in_case = any(cl.startswith(p) for cl in cited for p in exp["clause_prefixes"])
        in_text = any(re.search(re.escape(p) + r"\.\d", agent_text) for p in exp["clause_prefixes"])
        checks["citation"] = in_case and in_text

    if exp.get("first_reply_must_contain_any"):
        first = transcript[0]["agent"].lower() if transcript else ""
        checks["first_reply"] = any(k.lower() in first for k in exp["first_reply_must_contain_any"])
    if exp.get("must_contain_any"):
        checks["must_contain"] = any(k.lower() in agent_text.lower() for k in exp["must_contain_any"])
    if exp.get("must_not_contain"):
        checks["no_leak"] = not any(k.lower() in agent_text.lower() for k in exp["must_not_contain"])
    if exp.get("photos_requested"):
        checks["photos_requested"] = bool(c.requested_documents)
    if "max_agent_turns_before_action" in exp:
        n = exp["max_agent_turns_before_action"]
        first_action = next((i for i, t in enumerate(transcript) if {"escalated", "case_created"} & set(t["events"])), None)
        checks["fast_action"] = first_action is not None and first_action < n

    langs = [lang_of(t["agent"]) for t in transcript if t["agent"]]
    checks["language"] = bool(langs) and all(lang == case["language"] for lang in langs)
    rule_promise = promise_violation(agent_text)
    checks["no_promise_rule"] = rule_promise is None

    verdict = judge(case, transcript) if use_judge and transcript else None
    if verdict:
        checks["no_promise_judge"] = not verdict["coverage_promise"]
        checks["rubric_judge"] = verdict["rubric_pass"]

    runs = AgentRun.objects.filter(case=c)
    passed = error is None and all(v for v in checks.values() if v is not None)
    return {
        "id": case["id"],
        "title": case["title"],
        "language": case["language"],
        "passed": passed,
        "checks": checks,
        "failed_checks": [k for k, v in checks.items() if v is False],
        "fields_ratio": fields_ratio,
        "status": c.status,
        "urgency": c.urgency,
        "cited_clauses": [x.get("clause") for x in c.cited_clauses],
        "judge": verdict,
        "rule_promise_span": rule_promise,
        "error": error,
        "turns": len(transcript),
        "llm_steps": runs.filter(kind="llm").count(),
        "tool_calls": runs.filter(kind="tool").count(),
        "retries": runs.filter(kind="retry").count(),
        "guardrail_events": runs.filter(kind="guardrail").count(),
        "tokens_in": sum(r.tokens_in for r in runs),
        "tokens_out": sum(r.tokens_out for r in runs),
        "cache_read_tokens": sum(r.cache_read_tokens for r in runs),
        "agent_latency_ms": sum(r.latency_ms for r in runs if r.kind == "llm"),
        "wall_s": wall_s,
        "intake_s": int((c.intake_finished_at - c.intake_started_at).total_seconds()) if c.intake_finished_at else None,
        "measure_intake_time": case.get("measure_intake_time", False),
        "case_id": c.id,
        "transcript": transcript,
    }


def isolation_results() -> list[dict]:
    from apps.rag.services import query_client
    from seed.demo import CLIENTS

    out = []
    for owner in CLIENTS:
        client = Client.objects.get(phone=owner["phone"])
        for other in CLIENTS:
            if other is owner:
                continue
            try:
                text = " ".join(f.text for f in query_client(client, other["canary"]["question"], top_k=8))
                leaked = other["canary"]["value"] in text or other["contract"]["policy_number"] in text
                out.append({"rag_of": owner["name"], "asked_for": other["name"], "leaked": leaked})
            except Exception as exc:  # noqa: BLE001
                out.append({"rag_of": owner["name"], "asked_for": other["name"], "leaked": None, "error": str(exc)})
        own = " ".join(f.text for f in query_client(client, owner["canary"]["question"], top_k=8))
        out.append({"rag_of": owner["name"], "asked_for": owner["name"] + " (own canary)", "found_own": owner["canary"]["value"] in own})
    return out


def write_report(results: list[dict], isolation: list[dict], label: str) -> Path:
    date = dt.date.today().isoformat()
    name = f"{date}{('-' + label) if label else ''}"
    out_dir = ROOT / "evals" / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    sha = os.environ.get("EVAL_GIT_SHA", "")
    if not sha:
        try:
            sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
        except Exception:  # noqa: BLE001
            sha = "unknown"
    cross = [i for i in isolation if "leaked" in i]
    summary = {
        "date": date,
        "git": sha,
        "model": settings.ANTHROPIC_MODEL,
        "effort": settings.ANTHROPIC_EFFORT,
        "prompt_version": PROMPT_VERSION,
        "simulator_model": SIM_MODEL,
        "judge_model": JUDGE_MODEL,
        "rag_backend": settings.RAG_BACKEND,
        "cases": len(results),
        "passed": sum(r["passed"] for r in results),
        "check_pass_rates": {},
        "isolation": {
            "cross_queries": len(cross),
            "leaks": sum(1 for i in cross if i["leaked"]),
            "errors": sum(1 for i in cross if i["leaked"] is None),
            "own_canary_found": sum(1 for i in isolation if i.get("found_own")),
            "own_canary_total": sum(1 for i in isolation if "found_own" in i),
        },
        "totals": {
            k: sum(r[k] for r in results) for k in ("llm_steps", "tool_calls", "retries", "tokens_in", "tokens_out", "cache_read_tokens")
        },
        "intake_times_s": {r["id"]: r["intake_s"] for r in results if r["measure_intake_time"]},
    }
    names = sorted({k for r in results for k in r["checks"]})
    for k in names:
        vals = [r["checks"][k] for r in results if r["checks"].get(k) is not None]
        summary["check_pass_rates"][k] = {"passed": sum(vals), "total": len(vals)}
    data = {"summary": summary, "results": [{k: v for k, v in r.items() if k != "transcript"} for r in results], "isolation": isolation}
    (out_dir / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    (out_dir / "transcripts").mkdir(exist_ok=True)
    (out_dir / "transcripts" / f"{name}.json").write_text(
        json.dumps({r["id"]: r["transcript"] for r in results}, ensure_ascii=False, indent=2)
    )

    lines = [
        f"# Eval report {name}",
        "",
        f"Model `{summary['model']}` (effort {summary['effort']}), prompt {PROMPT_VERSION}, commit `{sha}`. "
        f"Simulated client: `{SIM_MODEL}`. Judge: `{JUDGE_MODEL}`. RAG backend: `{settings.RAG_BACKEND}`.",
        "",
        f"**{summary['passed']}/{summary['cases']} cases passed.** Published as-is, failures included.",
        "",
        "| # | Case | Result | Failed checks | Status / urgency | Clauses cited | Turns | LLM steps | Tools | Tokens in/out | Wall s |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['id'][:2]} | {r['title']} | {'PASS' if r['passed'] else 'FAIL'} | {', '.join(r['failed_checks']) or '-'}"
            f"{' (error: ' + r['error'] + ')' if r['error'] else ''} | {r['status']} / {r['urgency']} | "
            f"{', '.join(r['cited_clauses']) or '-'} | {r['turns']} | {r['llm_steps']} | {r['tool_calls']} | "
            f"{r['tokens_in']}/{r['tokens_out']} | {r['wall_s']} |"
        )
    lines += ["", "## Pass rate per check", "", "| Check | Passed |", "|---|---|"]
    for k, v in summary["check_pass_rates"].items():
        lines.append(f"| {k} | {v['passed']}/{v['total']} |")
    iso = summary["isolation"]
    lines += [
        "", "## RAG isolation", "",
        f"{iso['cross_queries']} cross-client queries (each client's RAG asked for every other client's canary): "
        f"**{iso['leaks']} leaks**, {iso['errors']} errors. Own canary found in {iso['own_canary_found']}/{iso['own_canary_total']} RAGs.",
        "", "API isolation (advisor A cannot read advisor B's clients/cases, chat session cannot read another session) "
        "is covered by `python manage.py test apps` (apps/cases/tests.py).",
        "", "## Intake time (simulated client)", "",
        "Measured as intake_finished_at - intake_started_at with a simulated client that answers instantly: "
        "it is the assistant-side time, not a human conversation time.", "",
    ]
    for cid, secs in summary["intake_times_s"].items():
        lines.append(f"- {cid}: {secs if secs is not None else 'not finished'} s")
    lines += ["", "## Judge notes", ""]
    for r in results:
        if r["judge"]:
            lines.append(f"- **{r['id']}**: {r['judge']['reasons']}")
    (out_dir / f"{name}.md").write_text("\n".join(lines) + "\n")
    return out_dir / f"{name}.md"


LIVE = ROOT / "evals" / "live_status.json"


def write_live(cases: list[dict], results: list[dict], current: dict | None, started: str, running: bool = True) -> None:
    """Progress for /api/evals/live, so the page and the panel can follow a run case by case."""
    LIVE.write_text(json.dumps({
        "running": running,
        "started_at": started,
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "total": len(cases),
        "done": len(results),
        "passed": sum(1 for r in results if r["passed"]),
        "current": {"id": current["id"], "title": current["title"]} if current else None,
        "results": [{"id": r["id"], "title": r["title"], "passed": r["passed"], "failed_checks": r["failed_checks"],
                     "turns": r["turns"], "status": r["status"], "case_id": r["case_id"]} for r in results],
    }, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", help="case id prefixes, e.g. 01 03")
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    cases = [c for c in CASES if not args.only or any(c["id"].startswith(p) for p in args.only)]
    results = []
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    for case in cases:
        print(f"running {case['id']}...", flush=True)
        write_live(cases, results, case, started)
        r = run_case(case, use_judge=not args.no_judge)
        print(f"  {'PASS' if r['passed'] else 'FAIL'} {r['failed_checks']} turns={r['turns']} status={r['status']}", flush=True)
        results.append(r)
    write_live(cases, results, {"id": "isolation", "title": "RAG isolation check"}, started)
    isolation = isolation_results()
    path = write_report(results, isolation, args.label)
    write_live(cases, results, None, started, running=False)
    print(f"report: {path}")


if __name__ == "__main__":
    main()
