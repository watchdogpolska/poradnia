from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class PendingUpload(models.Model):
    """A file sent with a one-time link, waiting for the letter it belongs to."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    filename = models.CharField(max_length=255)
    file = models.FileField(upload_to="mcp_uploads/%Y/%m/%d", blank=True)
    # Kept after use, so that a repeated call finds the letter already sent.
    letter = models.ForeignKey(
        "letters.Letter", on_delete=models.CASCADE, null=True, blank=True
    )
    created_on = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Pending upload")
        verbose_name_plural = _("Pending uploads")
        ordering = ["pk"]

    def __str__(self):
        return self.filename
