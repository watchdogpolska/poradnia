import json
from unittest import mock

from allauth.idp.oidc.models import Token
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings

from poradnia.cases.factories import CaseFactory
from poradnia.cases.models import Case
from poradnia.mcp import protocol, scopes
from poradnia.mcp.tests.base import RESOURCE, McpTestCase


class DisabledTestCase(TestCase):
    @override_settings(ROOT_URLCONF="config.urls")
    def test_no_urls_by_default(self):
        for path in (
            "/mcp",
            "/.well-known/oauth-protected-resource/mcp",
            "/.well-known/openid-configuration",
            "/identity/o/authorize",
            "/uzytkownik/~aplikacje/",
        ):
            self.assertEqual(self.client.get(path).status_code, 404, path)


class AuthenticationTestCase(McpTestCase):
    def assertUnauthorized(self, response):
        self.assertEqual(response.status_code, 401)
        self.assertIn(
            'resource_metadata="http://testserver/.well-known/'
            'oauth-protected-resource/mcp"',
            response["WWW-Authenticate"],
        )

    def test_no_token(self):
        response = self.rpc("tools/list", token=None)
        self.assertUnauthorized(response)
        self.assertIn('scope="cases:read cases:write"', response["WWW-Authenticate"])
        self.assertNotIn("error=", response["WWW-Authenticate"])

    def test_session_is_not_enough(self):
        self.client.force_login(self.user)
        self.assertUnauthorized(self.rpc("tools/list", token=None))

    def test_unknown_token(self):
        response = self.rpc("tools/list", token="other")
        self.assertUnauthorized(response)
        self.assertIn('error="invalid_token"', response["WWW-Authenticate"])

    def test_token_in_query_is_ignored(self):
        self.assertEqual(
            self.client.post("/mcp?access_token=secret-token").status_code, 401
        )

    def test_expired_token(self):
        self.create_token(value="old", expires_in=-1)
        self.assertUnauthorized(self.rpc("tools/list", token="old"))

    def test_refresh_token_is_not_accepted(self):
        self.create_token(value="refresh", type=Token.Type.REFRESH_TOKEN)
        self.assertUnauthorized(self.rpc("tools/list", token="refresh"))

    def test_token_without_resource(self):
        self.create_token(value="no-resource", resources=())
        self.assertUnauthorized(self.rpc("tools/list", token="no-resource"))

    def test_token_for_another_resource(self):
        for index, resource in enumerate(("http://testserver/", RESOURCE + "/x")):
            self.create_token(value=f"r{index}", resources=(resource,))
            self.assertUnauthorized(self.rpc("tools/list", token=f"r{index}"))

    def test_changed_password_ends_access(self):
        self.user.set_password("another password")
        self.user.save()
        self.assertUnauthorized(self.rpc("tools/list"))

    def test_blocked_account(self):
        self.user.is_active = False
        self.user.save()
        self.assertUnauthorized(self.rpc("tools/list"))

    def test_forced_password_change(self):
        self.user.must_change_password = True
        self.user.save()
        self.assertEqual(self.rpc("tools/list").status_code, 403)

    def test_team_accounts_are_refused(self):
        for flag in ("is_staff", "is_superuser"):
            with self.subTest(flag):
                setattr(self.user, flag, True)
                self.user.save()
                self.assertEqual(self.rpc("tools/list").status_code, 403)
                setattr(self.user, flag, False)
                self.user.save()

    def test_global_view_permission_is_refused(self):
        permission, _created = Permission.objects.get_or_create(
            codename="can_view_all",
            content_type=ContentType.objects.get_for_model(Case),
        )
        self.user.user_permissions.add(permission)
        self.assertEqual(self.rpc("tools/list").status_code, 403)

    def test_origin(self):
        for origin, status in (
            ("https://claude.ai", 200),
            ("http://testserver", 200),
            ("https://claude.ai.example.com", 403),
            ("null", 403),
        ):
            with self.subTest(origin):
                response = self.rpc("tools/list", Origin=origin)
                self.assertEqual(response.status_code, status)

    def test_get_is_not_allowed(self):
        response = self.client.get(
            "/mcp", headers={"Authorization": "Bearer secret-token"}
        )
        self.assertEqual(response.status_code, 405)


class ScopeTestCase(McpTestCase):
    def setUp(self):
        super().setUp()
        self.create_token(value="read", granted=(scopes.READ,))

    def test_list_shows_only_granted_tools(self):
        tools = self.rpc("tools/list", token="read").json()["result"]["tools"]
        self.assertTrue(tools)
        self.assertTrue(all(tool["annotations"]["readOnlyHint"] for tool in tools))
        everything = self.rpc("tools/list").json()["result"]["tools"]
        self.assertEqual(
            {tool["name"] for tool in everything} - {tool["name"] for tool in tools},
            {"create_case", "add_letter", "add_court_case", "create_upload_link"},
        )

    def test_write_needs_its_own_scope(self):
        response = self.rpc(
            "tools/call",
            {"name": "create_case", "arguments": {"subject": "a", "text": "b"}},
            token="read",
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn('error="insufficient_scope"', response["WWW-Authenticate"])
        self.assertIn('scope="cases:read cases:write"', response["WWW-Authenticate"])
        self.assertFalse(self.user.case_client.exists())


class ProtocolTestCase(McpTestCase):
    def assertRPCError(self, response, status, code):
        self.assertEqual(response.status_code, status, response.content)
        self.assertEqual(response.json()["error"]["code"], code)

    def test_discover(self):
        result = self.rpc("server/discover").json()["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertIn(protocol.MODERN_VERSION, result["supportedVersions"])
        self.assertIn("ttlMs", result)
        self.assertEqual(
            result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "poradnia"
        )

    def test_header_mismatch(self):
        for headers in (
            {"Mcp-Method": "tools/call"},
            {"MCP-Protocol-Version": "2025-11-25"},
        ):
            with self.subTest(headers):
                self.assertRPCError(self.rpc("tools/list", **headers), 400, -32020)
        response = self.rpc(
            "tools/call", {"name": "list_cases"}, **{"Mcp-Name": "get_case"}
        )
        self.assertRPCError(response, 400, -32020)

    def test_encoded_name_header(self):
        response = self.rpc(
            "tools/call",
            {"name": "list_cases"},
            **{"Mcp-Name": "=?base64?bGlzdF9jYXNlcw==?="},
        )
        self.assertEqual(response.status_code, 200)

    def test_broken_encoded_name_header(self):
        response = self.rpc(
            "tools/call", {"name": "list_cases"}, **{"Mcp-Name": "=?base64?*?="}
        )
        self.assertRPCError(response, 400, -32020)

    def test_missing_metadata(self):
        prefix = protocol.META_PREFIX
        for meta, code in (
            (None, -32602),
            ({prefix + "protocolVersion": protocol.MODERN_VERSION}, -32602),
            (
                {
                    prefix + "protocolVersion": "2099-01-01",
                    prefix + "clientCapabilities": {},
                },
                -32022,
            ),
        ):
            message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            version = protocol.MODERN_VERSION
            if meta:
                message["params"] = {"_meta": meta}
                version = meta[prefix + "protocolVersion"]
            with self.subTest(meta):
                response = self.post(message, **{"MCP-Protocol-Version": version})
                self.assertRPCError(response, 400, code)

    def test_unsupported_version(self):
        response = self.post(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            **{"MCP-Protocol-Version": "1900-01-01"},
        )
        self.assertRPCError(response, 400, -32022)
        self.assertIn(
            protocol.MODERN_VERSION, response.json()["error"]["data"]["supported"]
        )

    def test_unknown_method(self):
        self.assertRPCError(self.rpc("prompts/list"), 404, -32601)

    def test_handshake_of_earlier_revisions(self):
        for requested, expected in (
            ("2025-06-18", "2025-06-18"),
            ("2024-11-05", "2025-11-25"),
        ):
            response = self.post(
                {
                    "jsonrpc": "2.0",
                    "id": 0,
                    "method": "initialize",
                    "params": {"protocolVersion": requested, "capabilities": {}},
                }
            )
            self.assertEqual(response.json()["id"], 0)
            result = response.json()["result"]
            self.assertEqual(result["protocolVersion"], expected)
        response = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual((response.status_code, response.content), (202, b""))
        response = self.post(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            **{"MCP-Protocol-Version": "2025-06-18"},
        )
        self.assertNotIn("resultType", response.json()["result"])
        ping = self.post({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(ping.json()["result"], {})
        self.assertTrue(response.json()["result"]["tools"])

    def test_malformed_messages(self):
        for body, code in (
            ("{", -32700),
            ("[]", -32600),
            ('{"jsonrpc": "2.0", "id": null, "method": "ping"}', -32600),
            ('{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": []}', -32600),
        ):
            with self.subTest(body):
                self.assertRPCError(self.post(body), 400, code)

    def test_unknown_tool(self):
        self.assertRPCError(self.rpc("tools/call", {"name": "drop"}), 200, -32602)

    def test_arguments_have_to_be_an_object(self):
        response = self.rpc("tools/call", {"name": "list_cases", "arguments": ["a"]})
        self.assertRPCError(response, 400, -32602)

    def test_published_schemas(self):
        for tool in self.rpc("tools/list").json()["result"]["tools"]:
            schema = tool["inputSchema"]
            self.assertFalse(schema["additionalProperties"])
            self.assertLessEqual(
                set(schema.get("required", [])), {*schema["properties"]}
            )
            self.assertTrue(tool["description"])

    def test_invalid_arguments(self):
        for arguments in (
            {"limit": 0},
            {"limit": 101},
            {"limit": True},
            {"limit": "5"},
            {"status": "other"},
            {"client": 1},
        ):
            with self.subTest(arguments):
                self.call_error("list_cases", **arguments)
        self.assertIn("required", self.call_error("get_case"))

    def test_failure_does_not_leak_details(self):
        with mock.patch.object(
            protocol, "clean_arguments", side_effect=RuntimeError("secret detail")
        ):
            with self.assertLogs("poradnia.mcp", "ERROR"):
                response = self.rpc("tools/call", {"name": "list_cases"})
        self.assertRPCError(response, 500, -32603)
        self.assertNotIn(b"secret detail", response.content)

    @override_settings(ACCOUNT_RATE_LIMITS={"mcp_request": "2/m/key"})
    def test_request_limit(self):
        self.rpc("tools/list")
        self.rpc("tools/list")
        self.assertEqual(self.rpc("tools/list").status_code, 429)

    def test_log_has_no_content(self):
        case = CaseFactory(client=self.user, name="Tajna sprawa")
        with self.assertLogs("poradnia.mcp", "INFO") as logs:
            self.call("get_case", case_id=case.pk)
            self.call_error("add_letter", case_id=0, text="tajny list")
        output = "\n".join(logs.output)
        self.assertIn(f"tool=get_case user={self.user.pk}", output)
        self.assertIn(f"case={case.pk} outcome=ok", output)
        self.assertNotIn("tajn", output.lower())
        self.assertNotIn("secret-token", output)

    @override_settings(
        ACCOUNT_RATE_LIMITS={"mcp_request": "99/m/key", "mcp_write": "2/h/key"}
    )
    def test_log_has_the_kind_of_refusal(self):
        foreign = CaseFactory()
        own = CaseFactory(client=self.user)
        for outcome, case_id, arguments in (
            ("invalid", None, {"case_id": "tajne", "text": "x"}),
            ("denied", foreign.pk, {"case_id": foreign.pk, "text": "x"}),
            ("refused", own.pk, {"case_id": own.pk, "text": "x", "upload_ids": [1]}),
            ("limited", own.pk, {"case_id": own.pk, "text": "x"}),
        ):
            with (
                self.subTest(outcome),
                self.assertLogs("poradnia.mcp", "INFO") as logs,
            ):
                self.call_error("add_letter", **arguments)
            self.assertIn(f"case={case_id} outcome={outcome}", logs.output[0])
            self.assertNotIn("tajne", logs.output[0])

    def test_polish_characters_are_readable(self):
        CaseFactory(client=self.user, name="Zażółć")
        self.assertIn(
            "Zażółć",
            json.loads(self.rpc("tools/call", {"name": "list_cases"}).content)[
                "result"
            ]["content"][0]["text"],
        )
