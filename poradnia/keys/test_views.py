from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils.translation import gettext as _

from poradnia.keys.models import Key
from poradnia.users.factories import UserFactory


class KeyDeleteViewTestCase(TestCase):
    def test_delete_returns_to_the_list_with_a_message(self):
        user = UserFactory(is_staff=True, is_superuser=True)
        key = Key.objects.create(user=user, description="calendar")
        self.client.force_login(user)

        response = self.client.post(reverse("keys:delete", kwargs={"pk": key.pk}))

        self.assertRedirects(
            response, reverse("keys:list"), fetch_redirect_response=False
        )
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            [_("{object} deleted!").format(object=key)],
        )
        self.assertFalse(Key.objects.filter(pk=key.pk).exists())
