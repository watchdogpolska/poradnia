import base64

from django.test import TestCase
from django.urls import reverse

from poradnia.keys.models import Key
from poradnia.users.factories import UserFactory


class KeyAuthMixinTestCase(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.key = Key.objects.create(user=self.user, description="calendar")
        self.url = reverse("events:calendar_ical")

    def _get(self, authorization):
        return self.client.get(self.url, headers={"authorization": authorization})

    def _get_basic(self, credentials):
        return self._get("Basic " + base64.b64encode(credentials).decode("ascii"))

    def test_basic_header_with_valid_key(self):
        response = self._get_basic(f"{self.user.username}:{self.key.password}".encode())
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"BEGIN:VCALENDAR", response.content)
        self.key.refresh_from_db()
        self.assertIsNotNone(self.key.used_on)

    def test_basic_header_with_wrong_key(self):
        response = self._get_basic(f"{self.user.username}:wrong".encode())
        self.assertEqual(response.status_code, 401)

    def test_basic_header_keeps_colons_in_key(self):
        Key.objects.create(user=self.user, description="colon", password="a:b:c")
        response = self._get_basic(f"{self.user.username}:a:b:c".encode())
        self.assertEqual(response.status_code, 200)

    def test_basic_header_with_non_ascii_username(self):
        user = UserFactory(username="zażółć")
        key = Key.objects.create(user=user, description="calendar")
        response = self._get_basic(f"{user.username}:{key.password}".encode())
        self.assertEqual(response.status_code, 200)

    def test_malformed_basic_header_is_unauthorized(self):
        headers = {
            "bad padding": "Basic abc",
            "non-ascii": "Basic żółć",
            "not utf-8": "Basic " + base64.b64encode(b"\xff\xfe:x").decode("ascii"),
            "no colon": "Basic " + base64.b64encode(b"username").decode("ascii"),
            "no credentials": "Basic",
        }
        for name, header in headers.items():
            with self.subTest(name):
                self.assertEqual(self._get(header).status_code, 401)

    def test_query_string_credentials(self):
        response = self.client.get(
            self.url, {"user": self.user.username, "password": self.key.password}
        )
        self.assertEqual(response.status_code, 200)

    def test_no_credentials(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)
