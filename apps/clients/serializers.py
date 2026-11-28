from rest_framework import serializers

from .models import Client, Contract


class ContractSerializer(serializers.ModelSerializer):
    file_name = serializers.SerializerMethodField()

    class Meta:
        model = Contract
        fields = ["id", "type", "policy_number", "insurer_name", "file_name", "ingest_status", "ingest_error",
                  "valid_from", "valid_to", "created_at"]
        read_only_fields = ["ingest_status", "ingest_error", "created_at"]

    def get_file_name(self, obj) -> str:
        return obj.file.name.rsplit("/", 1)[-1] if obj.file else ""


class ClientSerializer(serializers.ModelSerializer):
    contracts = ContractSerializer(many=True, read_only=True)
    cases_count = serializers.SerializerMethodField()

    class Meta:
        model = Client
        # rag_id is deliberately absent.
        fields = ["id", "name", "phone", "language", "is_demo", "rag_status", "rag_error", "contracts", "cases_count", "created_at"]
        read_only_fields = ["is_demo", "rag_status", "rag_error", "created_at"]

    def get_cases_count(self, obj) -> int:
        return obj.cases.filter(is_eval=False).exclude(status="intake", messages__isnull=True).distinct().count()

    def validate_phone(self, value: str) -> str:
        value = value.replace(" ", "")
        if not value.startswith("+") or not value[1:].isdigit() or not 8 <= len(value) <= 16:
            raise serializers.ValidationError("Use E.164 format, e.g. +351910000000")
        return value
