from django.db import models

LANGUAGES = [("pt", "Português"), ("en", "English")]
RAG_STATUS = [("none", "none"), ("pending", "pending"), ("ready", "ready"), ("error", "error")]


class Client(models.Model):
    advisor = models.ForeignKey("advisors.Advisor", on_delete=models.CASCADE, related_name="clients")
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, unique=True, help_text="E.164, e.g. +351910000001")
    language = models.CharField(max_length=2, choices=LANGUAGES, default="pt")
    is_demo = models.BooleanField(default=False)
    demo_blurb = models.CharField(max_length=200, blank=True)
    # Private: resolved server-side only, never serialized, never shown to the model.
    rag_id = models.CharField(max_length=64, blank=True)
    rag_status = models.CharField(max_length=10, choices=RAG_STATUS, default="none")
    rag_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    @property
    def first_name(self) -> str:
        return self.name.split(" ")[0]

    def __str__(self) -> str:
        return f"{self.name} ({self.phone})"


class Contract(models.Model):
    TYPES = [("auto", "auto"), ("home", "home"), ("health", "health"), ("other", "other")]
    INGEST = [("pending", "pending"), ("ready", "ready"), ("error", "error")]

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="contracts")
    type = models.CharField(max_length=10, choices=TYPES)
    policy_number = models.CharField(max_length=40)
    insurer_name = models.CharField(max_length=120)
    file = models.FileField(upload_to="contracts/")
    ingest_status = models.CharField(max_length=10, choices=INGEST, default="pending")
    ingest_error = models.TextField(blank=True)
    rag_source_id = models.CharField(max_length=64, blank=True)
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.type} {self.policy_number}"
