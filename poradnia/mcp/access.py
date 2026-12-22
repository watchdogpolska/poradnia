from django.urls import reverse


def is_account_supported(user):
    """
    Only client accounts may connect an application.

    Staff see other people's cases, so they are left out until the team decides
    what an external assistant may do with those. The global permission is
    checked separately because it can be granted without the staff flag.
    """
    return not (
        user.is_staff or user.is_superuser or user.has_perm("cases.can_view_all")
    )


def get_resource_url(request):
    """The RFC 8707 resource identifier: the exact URL of the MCP endpoint."""
    return request.build_absolute_uri(reverse("mcp:endpoint"))
