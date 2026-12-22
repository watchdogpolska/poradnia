import json

from allauth.idp.oidc.models import Client, Token
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from poradnia.mcp import scopes
from poradnia.mcp.protocol import META_PREFIX, MODERN_VERSION
from poradnia.users.factories import UserFactory

RESOURCE = "http://testserver/mcp"
CLIENT_ID = "https://claude.ai/oauth/test-client-metadata"


@override_settings(ROOT_URLCONF="poradnia.mcp.tests.urls")
class McpTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = UserFactory()
        self.oauth_client = Client.objects.create(
            id=CLIENT_ID, name="Claude", type=Client.Type.PUBLIC
        )
        self.token = self.create_token()

    def create_token(
        self,
        user=None,
        value="secret-token",
        granted=(scopes.READ, scopes.WRITE),
        resources=(RESOURCE,),
        expires_in=3600,
        type=Token.Type.ACCESS_TOKEN,
    ):
        token = Token(
            type=type,
            client=self.oauth_client,
            user=user or self.user,
            expires_at=timezone.now() + timezone.timedelta(seconds=expires_in),
        )
        token.set_value(value)
        token.set_scopes(list(granted))
        token.set_resources(resources)
        token.set_user_auth_hash()
        token.save()
        return token

    def post(self, message, token="secret-token", **headers):
        if token:
            headers.setdefault("Authorization", f"Bearer {token}")
        return self.client.post(
            "/mcp",
            message if isinstance(message, str) else json.dumps(message),
            content_type="application/json",
            headers=headers,
        )

    def rpc(self, method, params=None, token="secret-token", **headers):
        """A request of the current revision."""
        params = {
            **(params or {}),
            "_meta": {
                META_PREFIX + "protocolVersion": MODERN_VERSION,
                META_PREFIX + "clientCapabilities": {},
            },
        }
        headers = {
            "MCP-Protocol-Version": MODERN_VERSION,
            "Mcp-Method": method,
            **({"Mcp-Name": params["name"]} if "name" in params else {}),
            **headers,
        }
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return self.post(message, token=token, **headers)

    def call(self, name, token="secret-token", **arguments):
        response = self.rpc(
            "tools/call", {"name": name, "arguments": arguments}, token=token
        )
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()["result"]
        self.assertFalse(result["isError"], result)
        return json.loads(result["content"][0]["text"])

    def call_error(self, name, token="secret-token", **arguments):
        response = self.rpc(
            "tools/call", {"name": name, "arguments": arguments}, token=token
        )
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()["result"]
        self.assertTrue(result["isError"], result)
        return result["content"][0]["text"]
