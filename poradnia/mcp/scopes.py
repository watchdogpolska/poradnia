from django.utils.translation import gettext_lazy as _

READ = "cases:read"
WRITE = "cases:write"

# IDP_OIDC_SCOPE_CHOICES: the labels are shown on the consent page.
SCOPE_CHOICES = (
    (READ, _("Read your cases, letters, attachments and dates")),
    (WRITE, _("Report new cases and send letters on your behalf")),
)
