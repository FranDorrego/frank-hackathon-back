import threading

from django.db import close_old_connections
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from apps.rag.client import RagError
from apps.rag.services import answer_with_citations, delete_client_rag, ensure_client_rag, ingest_contract, query_client

from .models import Client, Contract
from .serializers import ClientSerializer, ContractSerializer

ALLOWED_CONTRACT_EXT = (".pdf", ".txt", ".md", ".docx")


def _ingest_in_background(contract_id: int) -> None:
    close_old_connections()
    try:
        ingest_contract(Contract.objects.get(id=contract_id))
    finally:
        close_old_connections()


class ClientViewSet(ModelViewSet):
    serializer_class = ClientSerializer
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self):
        # Every panel query is scoped to the logged-in advisor: another advisor's client is a 404.
        return Client.objects.filter(advisor__user=self.request.user).prefetch_related("contracts")

    def perform_create(self, serializer):
        client = serializer.save(advisor=self.request.user.advisor)
        try:
            ensure_client_rag(client)  # the client's own RAG exists from day one
        except RagError as exc:
            client.rag_status = "error"
            client.rag_error = str(exc)
            client.save(update_fields=["rag_status", "rag_error"])

    def perform_destroy(self, instance):
        if instance.is_demo:
            return
        delete_client_rag(instance)
        instance.delete()

    @action(detail=True, methods=["get", "post"], parser_classes=[MultiPartParser, FormParser])
    def contracts(self, request, pk=None):
        client = self.get_object()
        if request.method == "GET":
            return Response(ContractSerializer(client.contracts.all(), many=True).data)
        upload = request.FILES.get("file")
        if upload is None or not upload.name.lower().endswith(ALLOWED_CONTRACT_EXT) or upload.size > 20 * 1024 * 1024:
            return Response({"error": "file_required", "allowed": ALLOWED_CONTRACT_EXT}, status=400)
        serializer = ContractSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        contract = serializer.save(client=client, file=upload)
        threading.Thread(target=_ingest_in_background, args=(contract.id,), daemon=True).start()
        return Response(ContractSerializer(contract).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def ask(self, request, pk=None):
        client = self.get_object()
        question = (request.data.get("question") or "").strip()[:1000]
        if not question:
            return Response({"error": "question_required"}, status=400)
        try:
            fragments = query_client(client, question, top_k=5)
        except RagError as exc:
            return Response({"error": "rag_unavailable", "detail": str(exc)}, status=503)
        lang = request.user.advisor.language
        return Response(answer_with_citations(question, fragments, lang))
