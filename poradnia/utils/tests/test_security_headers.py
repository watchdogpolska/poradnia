from django.test import TestCase, override_settings


class SecurityHeadersTestCase(TestCase):
    def test_pages_have_security_headers(self):
        response = self.client.get("/")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        self.assertNotIn("Strict-Transport-Security", response)

    @override_settings(SECURE_HSTS_SECONDS=3600)
    def test_hsts_only_over_https(self):
        response = self.client.get("/", secure=True)
        self.assertEqual(response["Strict-Transport-Security"], "max-age=3600")
        self.assertNotIn("Strict-Transport-Security", self.client.get("/"))
