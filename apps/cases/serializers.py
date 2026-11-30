from rest_framework import serializers

from apps.agent.schema import FIELDS

from .models import AgentRun, Case, CaseFile, Message


class MessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Message
        fields = ["id", "channel", "role", "content", "attachments", "created_at"]


class CaseFileSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = CaseFile
        fields = ["id", "kind", "original_name", "description", "url", "created_at"]

    def get_url(self, obj) -> str:
        return f"/api/cases/{obj.case_id}/files/{obj.id}"


class CaseListSerializer(serializers.ModelSerializer):
    reference = serializers.CharField(read_only=True)
    client_name = serializers.CharField(source="client.name", read_only=True)
    policy_number = serializers.SerializerMethodField()
    last_message = serializers.SerializerMethodField()
    message_count = serializers.SerializerMethodField()
    files_count = serializers.SerializerMethodField()
    filled_fields = serializers.SerializerMethodField()

    class Meta:
        model = Case
        fields = ["id", "reference", "client", "client_name", "type", "status", "urgency", "summary",
                  "missing_fields", "intake_started_at", "intake_finished_at", "created_at", "updated_at",
                  "is_eval", "policy_number", "last_message", "message_count", "files_count", "filled_fields"]

    def get_policy_number(self, obj) -> str:
        return obj.contract.policy_number if obj.contract else ""

    def get_last_message(self, obj):
        m = obj.messages.order_by("-created_at", "-id").first()
        return {"role": m.role, "content": m.content[:220], "created_at": m.created_at} if m else None

    def get_message_count(self, obj) -> int:
        return obj.messages.count()

    def get_files_count(self, obj) -> int:
        return obj.files.count()

    def get_filled_fields(self, obj) -> int:
        return sum(1 for v in (obj.data or {}).values() if v not in (None, ""))


class CaseDetailSerializer(CaseListSerializer):
    messages = MessageSerializer(many=True, read_only=True)
    files = CaseFileSerializer(many=True, read_only=True)
    field_labels = serializers.SerializerMethodField()
    contract = serializers.SerializerMethodField()
    client_phone = serializers.CharField(source="client.phone", read_only=True)
    intake_seconds = serializers.SerializerMethodField()

    class Meta(CaseListSerializer.Meta):
        # rag_id, llm_messages and system_prompt are deliberately absent.
        fields = CaseListSerializer.Meta.fields + [
            "data", "cited_clauses", "retrieved_clauses", "requested_documents", "escalation_reason", "rag_status", "notified_at",
            "messages", "files", "field_labels", "contract", "client_phone", "intake_seconds",
        ]

    def get_field_labels(self, obj) -> dict:
        return {"tipo_sinistro": "Tipo de sinistro / Claim type", **{k: v["label"] for k, v in FIELDS.items()}}

    def get_contract(self, obj):
        c = obj.contract
        return {"type": c.type, "policy_number": c.policy_number, "insurer_name": c.insurer_name} if c else None

    def get_intake_seconds(self, obj):
        if obj.intake_finished_at:
            return int((obj.intake_finished_at - obj.intake_started_at).total_seconds())
        return None


class AgentRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentRun
        fields = ["id", "turn", "step", "kind", "tool_name", "model", "stop_reason", "input", "output",
                  "tokens_in", "tokens_out", "cache_read_tokens", "latency_ms", "created_at"]
