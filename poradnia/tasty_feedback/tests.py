from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils.translation import gettext as _

from poradnia.tasty_feedback.models import Feedback
from poradnia.users.factories import UserFactory


class FeedbackStatusViewTestCase(TestCase):
    def test_switches_the_status_and_keeps_the_feedback(self):
        user = UserFactory(is_staff=True, is_superuser=True)
        feedback = Feedback.objects.create(user=user, text="Broken link", url="/")
        self.client.force_login(user)
        url = reverse("tasty_feedback:status", kwargs={"pk": feedback.pk})

        for status in (not feedback.status, feedback.status):
            response = self.client.post(url)
            self.assertRedirects(
                response,
                reverse("tasty_feedback:list"),
                fetch_redirect_response=False,
            )
            self.assertEqual(Feedback.objects.get(pk=feedback.pk).status, status)
        self.assertIn(
            _("%s updated") % feedback,
            [str(message) for message in get_messages(response.wsgi_request)],
        )
