from django.db import models


class LocalRag(models.Model):
    """Only used by the `local` RAG backend (tests and offline development)."""

    name = models.CharField(max_length=120, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)


class LocalChunk(models.Model):
    rag = models.ForeignKey(LocalRag, on_delete=models.CASCADE, related_name="chunks")
    source_name = models.CharField(max_length=200)
    source_id = models.CharField(max_length=64)
    text = models.TextField()
