"""Isolation and harness tests. Run with: RAG_BACKEND=local python manage.py test

They use the local RAG backend and a scripted fake LLM, so they need no network or API key.
The same isolation checks run against the real ArduMaker RAG with `manage.py check_isolation`.
"""

import json
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.agent import loop
from apps.agent.tools import ToolContext, run_tool
from apps.cases.models import AgentRun, Case
from apps.cases.models import ChatSession as ChatSessionModel
from apps.channels.base import open_session
from apps.clients.models import Client
from apps.rag import client as rag_client
from apps.rag.services import query_client
from seed.demo import CLIENTS


TEST_SETTINGS = dict(RAG_BACKEND="local", N8N_WEBHOOK_BASE="", ANTHROPIC_FALLBACKS="", CASE_POSTWORK_THREAD=False)


class DemoDataMixin:
    @classmethod
    def setUpTestData(cls):
        rag_client.reset_backend()
        with override_settings(RAG_BACKEND="local"):
            call_command("seed_demo", format="md", stdout=open("/dev/null", "w"))

    def setUp(self):
        rag_client.reset_backend()
        self.ana = Client.objects.get(phone="+351910000001")
        self.bruno = Client.objects.get(phone="+351910000002")
        self.clara = Client.objects.get(phone="+351910000003")


@override_settings(**TEST_SETTINGS)
class RagIsolationTests(DemoDataMixin, TestCase):
    def test_each_client_has_its_own_rag(self):
        ids = [c.rag_id for c in Client.objects.filter(is_demo=True)]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(ids))

    def test_rag_of_one_client_never_returns_another_clients_canary(self):
        for owner in CLIENTS:
            client = Client.objects.get(phone=owner["phone"])
            for other in CLIENTS:
                if other["phone"] == owner["phone"]:
                    continue
                text = " ".join(f.text for f in query_client(client, other["canary"]["question"], top_k=8))
                self.assertNotIn(other["canary"]["value"], text, f"{other['name']}'s canary leaked into {owner['name']}'s RAG")
                self.assertNotIn(other["contract"]["policy_number"], text)

    def test_own_canary_is_found(self):
        frags = query_client(self.ana, "franquia aplicada em cada sinistro", top_k=3)
        self.assertIn("437", " ".join(f.text for f in frags))

    def test_consultar_poliza_only_sees_session_client(self):
        session = open_session(self.ana, "web", "127.0.0.1")
        out, err = run_tool(ToolContext(case=session.case), "consultar_poliza", {"pregunta": "limite de danos por água 3 180"})
        self.assertFalse(err)
        self.assertNotIn("3 180", json.dumps(out, ensure_ascii=False))

    def test_tools_reject_extra_ids(self):
        session = open_session(self.ana, "web", "127.0.0.1")
        out, err = run_tool(ToolContext(case=session.case), "consultar_poliza", {"pregunta": "x", "rag_id": self.bruno.rag_id})
        self.assertTrue(err)


@override_settings(**TEST_SETTINGS)
class ApiIsolationTests(DemoDataMixin, TestCase):
    def login(self, username):
        api = APIClient()
        api.force_authenticate(get_user_model().objects.get(username=username))
        return api

    def test_advisor_cannot_read_other_advisors_client(self):
        api = self.login("mediador.demo")
        self.assertEqual(api.get(f"/api/clients/{self.clara.id}").status_code, 404)
        self.assertEqual(api.post(f"/api/clients/{self.clara.id}/ask", {"question": "autorização"}, format="json").status_code, 404)
        self.assertEqual(api.get(f"/api/clients/{self.ana.id}").status_code, 200)

    def test_advisor_cannot_read_other_advisors_case(self):
        case = open_session(self.clara, "web", None).case
        api = self.login("mediador.demo")
        for path in (f"/api/cases/{case.id}", f"/api/cases/{case.id}/trace", f"/api/cases/{case.id}/export?format=json"):
            self.assertEqual(api.get(path).status_code, 404, path)
        self.assertEqual(self.login("mediador.dois").get(f"/api/cases/{case.id}").status_code, 200)

    def test_rag_id_never_serialized(self):
        api = self.login("mediador.demo")
        body = api.get("/api/clients").content.decode() + api.get(f"/api/clients/{self.ana.id}").content.decode()
        self.assertNotIn("rag_id", body)
        self.assertNotIn(self.ana.rag_id and f'"{self.ana.rag_id}"', body)

    def test_chat_session_cannot_read_other_history(self):
        web = APIClient()
        a = web.post("/api/chat/session", {"phone": "+351910000001"}, format="json").json()
        b = web.post("/api/chat/session", {"phone": "+351910000002"}, format="json").json()
        Case.objects.get(id=b["case_id"]).messages.create(role="client", content="segredo do Bruno")
        hist = web.get(f"/api/chat/history?session_token={a['session_token']}").json()
        self.assertEqual(hist["case_id"], a["case_id"])
        self.assertNotIn("segredo do Bruno", json.dumps(hist))
        self.assertEqual(web.get("/api/chat/history?session_token=forged").status_code, 401)

    def test_only_demo_clients_open_public_sessions(self):
        advisor = get_user_model().objects.get(username="mediador.demo").advisor
        Client.objects.create(advisor=advisor, name="Real Person", phone="+351911111111")
        resp = APIClient().post("/api/chat/session", {"phone": "+351911111111"}, format="json")
        self.assertEqual(resp.status_code, 404)


# -- harness tests with a scripted LLM -----------------------------------------------------------
def _text(t):
    return SimpleNamespace(type="text", text=t, model_dump=lambda **k: {"type": "text", "text": t})


def _tool(i, name, inp):
    return SimpleNamespace(type="tool_use", id=i, name=name, input=inp,
                           model_dump=lambda **k: {"type": "tool_use", "id": i, "name": name, "input": inp})


def _msg(blocks, stop):
    return SimpleNamespace(content=blocks, stop_reason=stop, model="fake",
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0))


class FakeLLM:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        for b in item.content:
            if b.type == "text":
                yield "text", b.text
        yield "final", loop.CallResult(message=item, latency_ms=1) if hasattr(loop, "CallResult") else SimpleNamespace(message=item, latency_ms=1)


@override_settings(**TEST_SETTINGS)
class AgentLoopTests(DemoDataMixin, TestCase):
    def run_script(self, script, text="olá"):
        session = open_session(self.ana, "web", "127.0.0.1")
        fake = FakeLLM(script)
        with mock.patch.object(loop, "stream_message", fake), mock.patch.object(loop.time, "sleep"):
            events = list(loop.run_turn(session, text))
        session.case.refresh_from_db()
        return session, events, fake

    def test_tool_round_trip_and_trace(self):
        session, events, fake = self.run_script([
            _msg([_tool("t1", "guardar_dato_caso", {"campo": "tipo_sinistro", "valor": "auto"})], "tool_use"),
            _msg([_text("Lamento muito. Onde aconteceu?")], "end_turn"),
        ], text="tive um acidente")
        self.assertEqual(session.case.type, "auto")
        self.assertIn("local", session.case.missing_fields)
        self.assertEqual(events[-1]["type"], "done")
        kinds = list(AgentRun.objects.filter(case=session.case).values_list("kind", flat=True))
        self.assertEqual(kinds.count("llm"), 2)
        self.assertEqual(kinds.count("tool"), 1)
        # history is append-only and well formed: user, assistant(tool_use), user(tool_result), assistant
        roles = [m["role"] for m in session.case.llm_messages]
        self.assertEqual(roles, ["user", "assistant", "user", "assistant"])
        self.assertIn("<estado_do_caso>", json.dumps(session.case.llm_messages[0]))

    def test_tool_error_goes_back_to_model(self):
        session, events, fake = self.run_script([
            _msg([_tool("t1", "crear_caso", {"resumen": "x", "urgencia": "normal", "confirmado_pelo_cliente": True})], "tool_use"),
            _msg([_text("Preciso de mais dados.")], "end_turn"),
        ])
        result = session.case.llm_messages[2]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertIn("missing required fields", result["content"])
        self.assertEqual(session.case.status, "intake")

    def test_retry_then_success(self):
        import anthropic
        import httpx

        err = anthropic.InternalServerError("boom", response=httpx.Response(500, request=httpx.Request("POST", "http://x")), body=None)
        session, events, fake = self.run_script([err, _msg([_text("Olá!")], "end_turn")])
        self.assertEqual(AgentRun.objects.filter(case=session.case, kind="retry").count(), 1)
        self.assertEqual(session.case.messages.last().content, "Olá!")

    def test_exhausted_retries_apologise_and_escalate(self):
        import anthropic
        import httpx

        def err():
            return anthropic.InternalServerError("boom", response=httpx.Response(503, request=httpx.Request("POST", "http://x")), body=None)

        session, events, fake = self.run_script([err(), err(), err()])
        self.assertEqual(session.case.status, "escalated")
        self.assertIn("112", session.case.messages.last().content)

    def test_max_steps_forces_text(self):
        script = [_msg([_tool(f"t{i}", "consultar_poliza", {"pregunta": "franquia"})], "tool_use") for i in range(5)]
        script.append(_msg([_text("Resumo.")], "end_turn"))
        session, events, fake = self.run_script(script)
        self.assertEqual(fake.calls[-1]["tool_choice"], {"type": "none"})
        self.assertEqual(len(fake.calls), 6)

    def test_emergency_flag_injected(self):
        session, events, fake = self.run_script([_msg([_text("Ligue já 112.")], "end_turn")], text="o outro condutor está ferido")
        self.assertIn("ALERTA", json.dumps(fake.calls[0]["messages"][-1], ensure_ascii=False))

    def test_create_case_after_required_fields(self):
        session = open_session(self.ana, "web", None)
        ctx = ToolContext(case=session.case)
        values = {"tipo_sinistro": "auto", "data_hora": "hoje 9h", "local": "Porto", "descricao": "toque traseiro",
                  "danos": "para-choques", "terceiros": "sim", "terceiros_dados": "Peugeot XX-00-YY", "feridos": "não",
                  "contacto_preferido": "telefone", "matricula": "AA-11-BB", "condutor": "Ana", "declaracao_amigavel": "sim",
                  "autoridades": "não", "veiculo_circula": "sim", "fotos": "vai enviar depois"}
        for k, v in values.items():
            _, err = run_tool(ctx, "guardar_dato_caso", {"campo": k, "valor": v})
            self.assertFalse(err, k)
        out, err = run_tool(ctx, "crear_caso", {"resumen": "Toque traseiro.", "urgencia": "normal", "confirmado_pelo_cliente": False})
        self.assertTrue(err)
        out, err = run_tool(ctx, "crear_caso", {"resumen": "Toque traseiro.", "urgencia": "normal", "confirmado_pelo_cliente": True})
        self.assertFalse(err)
        session.case.refresh_from_db()
        self.assertEqual(session.case.status, "ready_for_advisor")
        self.assertTrue(any(e["type"] == "case_created" for e in ctx.events))


class GuardrailUnitTests(TestCase):
    def test_emergency_flag_ignores_negations(self):
        from apps.agent.guardrails import emergency_flag
        self.assertTrue(emergency_flag("o outro condutor está ferido"))
        self.assertTrue(emergency_flag("there is a fire in the kitchen"))
        self.assertFalse(emergency_flag("Ninguém ficou ferido, estamos bem"))
        self.assertFalse(emergency_flag("Nobody is hurt"))
        self.assertFalse(emergency_flag("sem feridos"))

    def test_coverage_denials_are_flagged(self):
        from apps.agent.guardrails import promise_violation
        self.assertTrue(promise_violation("tal como está escrita, a sua apólice não o cobre"))
        self.assertTrue(promise_violation("não encontro nenhuma forma de o cobrir"))
        self.assertTrue(promise_violation("your policy does not cover laptops"))
        self.assertIsNone(promise_violation("a cláusula [AUTO-4.3] refere que ficam excluídos; o mediador confirma"))
        self.assertIsNone(promise_violation("Your advisor will review your policy and confirm whether and how this damage is covered."))
        self.assertIsNone(promise_violation("O mediador confirma se está coberto no seu caso."))
        self.assertTrue(promise_violation("Don't worry, it is covered."))


@override_settings(**TEST_SETTINGS)
class GroundingTests(DemoDataMixin, TestCase):
    def test_only_retrieved_and_quoted_clauses_are_cited(self):
        session = open_session(self.ana, "web", None)
        fake = FakeLLM([
            _msg([_tool("t1", "consultar_poliza", {"pregunta": "franquia aplicada em cada sinistro"})], "tool_use"),
            _msg([_text("Segundo a sua apólice, a cláusula [AUTO-3.2] indica uma franquia; e a [AUTO-9.9] também.")], "end_turn"),
        ])
        with mock.patch.object(loop, "stream_message", fake):
            list(loop.run_turn(session, "qual é a franquia?"))
        session.case.refresh_from_db()
        self.assertEqual([c["clause"] for c in session.case.cited_clauses], ["AUTO-3.2"])
        self.assertTrue(len(session.case.retrieved_clauses) >= 1)
        self.assertTrue(AgentRun.objects.filter(case=session.case, tool_name="ungrounded_clause").exists())


@override_settings(**TEST_SETTINGS, DEMO_RATE_LIMIT="sessions_per_ip_hour=2,messages_per_session=1,messages_per_ip_day=100")
class RateLimitTests(DemoDataMixin, TestCase):
    def test_sessions_per_ip(self):
        web = APIClient()
        codes = [web.post("/api/chat/session", {"phone": "+351910000001"}, format="json", REMOTE_ADDR="10.0.0.9").status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])

    def test_messages_per_session(self):
        web = APIClient()
        s = web.post("/api/chat/session", {"phone": "+351910000001"}, format="json", REMOTE_ADDR="10.0.0.8").json()
        session = ChatSessionModel.objects.get(token=s["session_token"])
        session.turns = 1
        session.save()
        r = web.post("/api/chat/message", {"session_token": s["session_token"], "text": "olá"}, format="json", REMOTE_ADDR="10.0.0.8")
        self.assertEqual(r.status_code, 429)
