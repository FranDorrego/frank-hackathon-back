from django.db import models


class Visit(models.Model):
    """One page view. `visitor` is a random id kept in a first-party cookie, one per device/browser.
    No IP address is stored: only the country the CDN reports for the request."""

    visitor = models.CharField(max_length=40, db_index=True)
    path = models.CharField(max_length=120)
    country = models.CharField(max_length=2, blank=True)
    device = models.CharField(max_length=10, blank=True)  # phone | tablet | desktop
    referrer = models.CharField(max_length=200, blank=True)
    language = models.CharField(max_length=5, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
