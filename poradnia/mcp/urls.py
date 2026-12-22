"""Included at the root of the site when ``settings.MCP_ENABLED`` is set."""

from allauth.idp.oidc.views import configuration
from django.urls import include, path

from poradnia.mcp import views

mcp_urlpatterns = [
    path("mcp", views.EndpointView.as_view(), name="endpoint"),
    path("mcp/upload/<str:token>", views.UploadView.as_view(), name="upload"),
    path("mcp/download/<str:token>", views.DownloadView.as_view(), name="download"),
    # RFC 9728 puts the path of the resource after the well-known part. Clients
    # that do not read WWW-Authenticate also try the address without it.
    path(
        ".well-known/oauth-protected-resource/mcp",
        views.ProtectedResourceMetadataView.as_view(),
        name="resource_metadata",
    ),
    path(
        ".well-known/oauth-protected-resource",
        views.ProtectedResourceMetadataView.as_view(),
    ),
    # allauth publishes only openid-configuration. This is the RFC 8414 name.
    path(".well-known/oauth-authorization-server", configuration),
    path(
        "uzytkownik/~aplikacje/",
        views.ConnectedAppsView.as_view(),
        name="connected_apps",
    ),
]

urlpatterns = [
    path("", include((mcp_urlpatterns, "mcp"))),
    # Has to come before the allauth view at the same address.
    path("identity/o/authorize", views.AuthorizationView.as_view()),
    path("", include("allauth.idp.urls")),
]
