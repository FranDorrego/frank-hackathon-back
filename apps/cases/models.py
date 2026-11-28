import secrets

from django.db import models


class Case(models.Model):
    STATUS = [
        ("intake", "intake"),
        ("ready_for_advisor", "ready_for_advisor"),
        ("in_progress", "in_progress"),
        ("closed", "closed"),
        ("escalated", "escalated"),
    ]
    URGENCY = [("low", "low"), ("normal", "normal"), ("high", "high")]
    TYPES = [("", ""), ("auto", "auto"), ("home", "home"), ("health", "health"), ("other", "other")]

    client = models.ForeignKey("clients.Client", on_delete=models.CASCADE, related_name="cases")
    contract = models.ForeignKey("clients.Contract", null=True, blank=True, on_delete=models.SET_NULL)
    type = models.CharField(max_length=10, choices=TYPES, blank=True)
    status = models.CharField(max_length=20, choices=STATUS, default="intake")
    urgency = models.CharField(max_length=10, choices=URGENCY, default="normal")
    data = models.JSONField(default=dict, blank=True)
    summary = models.TextField(blank=True)
    missing_fields = models.JSONField(default=list, blank=True)
    cited_clauses = models.JSONField(default=list, blank=True)  # clauses the agent actually quoted to the client
    retrieved_clauses = models.JSONField(default=list, blank=True)  # clauses returned by consultar_poliza
    requested_documents = models.JSONField(default=list, blank=True)
    escalation_reason = models.TextField(blank=True)
    # Agent memory: the exact Messages API history (append-only) and the frozen system prompt.
    llm_messages = models.JSONField(default=list, blank=True)
    system_prompt = models.TextField(blank=True)
    # Private: never serialized.
    rag_id = models.CharField(max_length=64, blank=True)
    rag_status = models.CharField(max_length=10, default="none")
    rag_error = models.TextField(blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    is_eval = models.BooleanField(default=False)
    intake_started_at = models.DateTimeField(auto_now_add=True)
    intake_finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def reference(self) -> str:
        return f"FH-{self.id:05d}"

    def __str__(self) -> str:
        return self.reference


class Message(models.Model):
    CHANNELS = [("web", "web"), ("whatsapp", "whatsapp")]
    ROLES = [("client", "client"), ("agent", "agent"), ("system", "system")]

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="messages")
    channel = models.CharField(max_length=10, choices=CHANNELS, default="web")
    role = models.CharField(max_length=10, choices=ROLES)
    content = models.TextField()
    attachments = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class CaseFile(models.Model):
    KINDS = [("photo", "photo"), ("document", "document"), ("report", "report")]

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to="cases/")
    kind = models.CharField(max_length=10, choices=KINDS, default="photo")
    description = models.TextField(blank=True)
    original_name = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class AgentRun(models.Model):
    KINDS = [
        ("llm", "llm"),
        ("tool", "tool"),
        ("retry", "retry"),
        ("error", "error"),
        ("guardrail", "guardrail"),
    ]

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="runs")
    turn = models.PositiveIntegerField()
    step = models.PositiveIntegerField()
    kind = models.CharField(max_length=10, choices=KINDS)
    tool_name = models.CharField(max_length=60, blank=True)
    model = models.CharField(max_length=60, blank=True)
    stop_reason = models.CharField(max_length=30, blank=True)
    input = models.JSONField(default=dict, blank=True)
    output = models.JSONField(default=dict, blank=True)
    tokens_in = models.PositiveIntegerField(default=0)
    tokens_out = models.PositiveIntegerField(default=0)
    cache_read_tokens = models.PositiveIntegerField(default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["turn", "step", "id"]


def new_token() -> str:
    return secrets.token_urlsafe(32)


class ChatSession(models.Model):
    """A client chat session. The token maps to exactly one client and one case: every RAG
    lookup and every history read is resolved from it on the server."""

    token = models.CharField(max_length=64, unique=True, default=new_token)
    client = models.ForeignKey("clients.Client", on_delete=models.CASCADE, related_name="sessions")
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="sessions")
    channel = models.CharField(max_length=10, default="web")
    language = models.CharField(max_length=2, default="pt")
    ip = models.GenericIPAddressField(null=True, blank=True)
    turns = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)
