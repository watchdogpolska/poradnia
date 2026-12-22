import base64
import hashlib
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

from allauth.idp.oidc.internal import cimd
from allauth.idp.oidc.models import Client, Token
from django.core.cache import cache
from django.test import TestCase, override_settings

from poradnia.cases.factories import CaseFactory
from poradnia.mcp import tasks
from poradnia.mcp.tests.base import CLIENT_ID, RESOURCE, McpTestCase
from poradnia.users.factories import StaffFactory, UserFactory

VERIFIER = "v" * 64
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
    .decode()
    .rstrip("=")
)
# The shape of https://claude.ai/oauth/claude-code-client-metadata.
METADATA = {
    "client_id": CLIENT_ID,
    "client_name": "Claude",
    "redirect_uris": [
        "https://claude.ai/api/mcp/auth_callback",
        "http://localhost/callback",
    ],
    "grant_types": ["authorization_code", "refresh_token"],
    "response_types": ["code"],
    "token_endpoint_auth_method": "none",
}


def fetch_client(client_id):
    return cimd.validate_metadata(client_id, urlsplit(client_id), METADATA)


@override_settings(ROOT_URLCONF="poradnia.mcp.tests.urls")
class OAuthTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        patcher = mock.patch.object(cimd, "fetch_client", side_effect=fetch_client)
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)
        self.user = UserFactory()
        self.client.force_login(self.user)

    def authorize_params(self, **kwargs):
        params = {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
            "scope": "cases:read cases:write",
            "state": "xyz",
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "resource": RESOURCE,
            **kwargs,
        }
        return {key: value for key, value in params.items() if value is not None}

    def open_consent(self, **kwargs):
        return self.client.get(
            f"/identity/o/authorize?{urlencode(self.authorize_params(**kwargs))}"
        )

    def grant(self, scopes=("cases:read", "cases:write"), action="grant", **kwargs):
        page = self.open_consent(**kwargs)
        self.assertEqual(page.status_code, 200, page.content)
        response = self.client.post(
            "/identity/o/authorize",
            {
                "request": page.context["form"].initial["request"],
                "scopes": scopes,
                "action": action,
            },
        )
        self.assertEqual(response.status_code, 302, response.content)
        return response["Location"]

    def exchange(self, **data):
        # A client application has no session on the website.
        return self.client_class().post(
            "/identity/o/api/token",
            {"client_id": CLIENT_ID, "resource": RESOURCE, **data},
        )

    def get_tokens(self, **kwargs):
        location = self.grant(**kwargs)
        code = parse_qs(urlsplit(location).query)["code"][0]
        response = self.exchange(
            grant_type="authorization_code",
            code=code,
            redirect_uri=kwargs.get(
                "redirect_uri", "https://claude.ai/api/mcp/auth_callback"
            ),
            code_verifier=VERIFIER,
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def list_cases(self, access_token):
        return self.client_class().post(
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_cases"},
            },
            content_type="application/json",
            headers={"Authorization": f"Bearer {access_token}"},
        )

    def test_metadata_leads_from_endpoint_to_authorization_server(self):
        challenge = self.client.post("/mcp")["WWW-Authenticate"]
        url = challenge.split('resource_metadata="')[1].split('"')[0]
        resource = self.client.get(urlsplit(url).path).json()
        self.assertEqual(resource["resource"], RESOURCE)
        for path in ("oauth-authorization-server", "openid-configuration"):
            data = self.client.get(f"/.well-known/{path}").json()
            self.assertEqual(data["issuer"], resource["authorization_servers"][0])
            self.assertEqual(data["scopes_supported"], ["cases:read", "cases:write"])
            self.assertEqual(data["code_challenge_methods_supported"], ["S256"])
            self.assertTrue(data["client_id_metadata_document_supported"])
            self.assertIn("none", data["token_endpoint_auth_methods_supported"])
            self.assertNotIn("registration_endpoint", data)

    def test_whole_flow(self):
        case = CaseFactory(client=self.user)
        page = self.open_consent()
        self.assertContains(page, "claude.ai")
        location = self.grant()
        self.assertTrue(location.startswith("https://claude.ai/api/mcp/auth_callback?"))
        self.assertEqual(parse_qs(urlsplit(location).query)["state"], ["xyz"])

        tokens = self.get_tokens()
        self.assertEqual(tokens["expires_in"], 3600)
        response = self.list_cases(tokens["access_token"])
        self.assertContains(response, case.name)

        refreshed = self.exchange(
            grant_type="refresh_token", refresh_token=tokens["refresh_token"]
        ).json()
        self.assertContains(self.list_cases(refreshed["access_token"]), case.name)
        reused = self.exchange(
            grant_type="refresh_token", refresh_token=tokens["refresh_token"]
        )
        self.assertEqual(reused.status_code, 400)

    def test_command_line_client_uses_any_local_port(self):
        tokens = self.get_tokens(redirect_uri="http://localhost:53124/callback")
        self.assertEqual(self.list_cases(tokens["access_token"]).status_code, 200)

    def test_user_can_grant_reading_only(self):
        tokens = self.get_tokens(scopes=["cases:read"])
        self.assertEqual(tokens["scope"], "cases:read")

    def test_grant_without_permissions(self):
        page = self.open_consent()
        data = {"request": page.context["form"].initial["request"], "action": "grant"}
        response = self.client.post("/identity/o/authorize", data)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["scopes"])
        self.assertContains(response, "errorlist")
        self.assertFalse(Token.objects.exists())

    def test_refusal(self):
        self.assertIn("error=access_denied", self.grant(action="cancel"))
        self.assertFalse(Token.objects.exists())

    def test_consent_is_not_covered_by_the_donate_popup(self):
        window = 'popup-container"'
        self.assertContains(self.client.get("/strony/regulamin-poradnictwa/"), window)
        self.assertNotContains(self.open_consent(), window)

    def test_consent_needs_login(self):
        self.client.logout()
        response = self.open_consent()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/konta/login/?next="))

    def test_consent_post_needs_csrf_token(self):
        page = self.open_consent()
        browser = self.client_class(enforce_csrf_checks=True)
        browser.force_login(self.user)
        response = browser.post(
            "/identity/o/authorize",
            {
                "request": page.context["form"].initial["request"],
                "scopes": ["cases:read"],
                "action": "grant",
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_team_member_cannot_consent(self):
        self.client.force_login(StaffFactory())
        with override_settings(MFA_ENFORCE_ENABLED=False):
            self.assertEqual(self.open_consent().status_code, 403)

    def test_forced_password_change_comes_first(self):
        self.user.must_change_password = True
        self.user.save()
        self.assertRedirects(
            self.open_consent(),
            "/konta/password/change/?next=/",
            fetch_redirect_response=False,
        )

    def test_rejected_requests(self):
        for kwargs in (
            {"client_id": "https://example.com/client.json"},
            {"redirect_uri": "https://example.com/callback"},
            {"resource": "https://example.com/mcp"},
            {"code_challenge": None, "code_challenge_method": None},
            {"scope": "cases:all"},
        ):
            with self.subTest(kwargs):
                response = self.open_consent(**kwargs)
                self.assertNotIn("form", response.context or {})
                if response.status_code == 302:
                    self.assertIn("error=", response["Location"])
        self.assertFalse(Token.objects.exists())

    def test_client_from_unknown_host_is_not_fetched(self):
        self.open_consent(client_id="https://example.com/client.json")
        self.assertFalse(
            Client.objects.filter(id="https://example.com/client.json").exists()
        )

    def test_wrong_verifier(self):
        code = parse_qs(urlsplit(self.grant()).query)["code"][0]
        response = self.exchange(
            grant_type="authorization_code",
            code=code,
            redirect_uri="https://claude.ai/api/mcp/auth_callback",
            code_verifier="w" * 64,
        )
        self.assertEqual(response.status_code, 400)

    def test_password_change_ends_refresh(self):
        tokens = self.get_tokens()
        self.user.set_password("another password")
        self.user.save()
        response = self.exchange(
            grant_type="refresh_token", refresh_token=tokens["refresh_token"]
        )
        self.assertEqual(response.status_code, 400)

    def test_disconnect(self):
        tokens = self.get_tokens()
        self.assertContains(self.client.get("/uzytkownik/~aplikacje/"), "Claude")
        self.client.post("/uzytkownik/~aplikacje/", {"client": CLIENT_ID})
        self.assertFalse(Token.objects.exists())
        self.assertEqual(self.list_cases(tokens["access_token"]).status_code, 401)
        response = self.exchange(
            grant_type="refresh_token", refresh_token=tokens["refresh_token"]
        )
        self.assertEqual(response.status_code, 400)


class ConnectedAppsTestCase(McpTestCase):
    def test_other_users_connection_is_separate(self):
        self.client.force_login(UserFactory())
        page = self.client.get("/uzytkownik/~aplikacje/")
        self.assertEqual(list(page.context["clients"]), [])
        response = self.client.post("/uzytkownik/~aplikacje/", {"client": CLIENT_ID})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.rpc("tools/list").status_code, 200)

    def test_client_is_listed_once(self):
        self.create_token(value="second")
        self.client.force_login(self.user)
        page = self.client.get("/uzytkownik/~aplikacje/")
        self.assertEqual(len(page.context["clients"]), 1)

    def test_query_count_does_not_grow(self):
        self.client.force_login(self.user)
        self.client.get("/uzytkownik/~aplikacje/")  # fills the caches
        with self.assertNumQueries(6):
            self.client.get("/uzytkownik/~aplikacje/")
        for index in range(3):
            self.oauth_client = Client.objects.create(
                id=f"{CLIENT_ID}-{index}", name="Claude", type=Client.Type.PUBLIC
            )
            self.create_token(value=f"token-{index}")
        with self.assertNumQueries(6):
            page = self.client.get("/uzytkownik/~aplikacje/")
        self.assertEqual(len(page.context["clients"]), 4)

    def test_expired_tokens_are_deleted(self):
        self.create_token(value="old", expires_in=-60)
        tasks.clear_expired_tokens_task()
        self.assertEqual([t.pk for t in Token.objects.all()], [self.token.pk])

    def test_link_in_profile(self):
        self.client.force_login(self.user)
        url = self.user.get_absolute_url()
        self.assertContains(self.client.get(url), "/uzytkownik/~aplikacje/")
        with override_settings(ROOT_URLCONF="config.urls"):
            self.assertNotContains(self.client.get(url), "~aplikacje")

    def test_page_needs_login(self):
        self.assertEqual(self.client.get("/uzytkownik/~aplikacje/").status_code, 302)
