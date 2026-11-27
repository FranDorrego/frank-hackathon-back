from django.conf import settings
from django.db import models


class Advisor(models.Model):
    """An insurance advisor (mediador). One login, one book of clients."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="advisor")
    name = models.CharField(max_length=120)
    email = models.EmailField(blank=True)
    language = models.CharField(max_length=2, choices=[("pt", "Português"), ("en", "English")], default="pt")

    def __str__(self) -> str:
        return self.name
