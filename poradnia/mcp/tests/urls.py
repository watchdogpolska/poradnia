"""The site with the MCP server turned on, whatever MCP_ENABLED says."""

from django.urls import include, path

urlpatterns = [
    path("", include("poradnia.mcp.urls")),
    path("", include("config.urls")),
]
