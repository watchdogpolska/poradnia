from django.test import TestCase
from django.urls import reverse

from poradnia.keys.models import Key
from poradnia.users.factories import UserFactory


class KeyAuthMixinTestCase(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.key = Key.objects.create(user=self.user, description="Calendar")

    def get_status(self, password):
        response = self.client.get(
            reverse("events:calendar_ical"),
            {"user": self.user.username, "password": password},
        )
        return response.status_code

    def test_accepts_a_valid_key(self):
        self.assertEqual(self.get_status(self.key.password), 200)
        self.key.refresh_from_db()
        self.assertIsNotNone(self.key.used_on)

    def test_rejects_an_unknown_key(self):
        self.assertEqual(self.get_status("wrong"), 401)
