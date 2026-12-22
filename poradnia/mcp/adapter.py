from allauth.idp.oidc.adapter import DefaultOIDCAdapter
from django.core.exceptions import ValidationError

from poradnia.mcp.access import get_resource_url


class OIDCAdapter(DefaultOIDCAdapter):
    def validate_resource_uris(self, *, uris, **kwargs):
        expected = get_resource_url(self.request)
        if any(uri != expected for uri in uris):
            raise ValidationError("Unknown resource.")

    def populate_server_metadata(self, data):
        # allauth lists everything it implements. Advertise what is used here.
        data["grant_types_supported"] = ["authorization_code", "refresh_token"]
        data["response_types_supported"] = ["code"]
        for name in (
            "device_authorization_endpoint",
            "end_session_endpoint",
            "userinfo_endpoint",
        ):
            data.pop(name, None)
