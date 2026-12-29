from unittest.mock import patch

import requests
from allauth.account.models import EmailAddress
from allauth.account.signals import email_confirmed, user_signed_up
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.timezone import now

from poradnia.users.factories import UserFactory
from poradnia.users.models import User
from poradnia.users.tasks import subscribe_to_newsletter

HTTP_POST = "poradnia.users.newsletter.requests.post"
enabled = override_settings(GETRESPONSE_API_KEY="key", GETRESPONSE_LIST_ID="list")


def get_response(status_code):
    response = requests.Response()
    response.status_code = status_code
    return response


class NewsletterCheckboxTestCase(TestCase):
    url = "account_signup"

    def sign_up(self, **data):
        data = {
            "username": "john",
            "email": "john@example.com",
            "first_name": "John",
            "last_name": "Smith",
            "password1": "correct-horse-battery",
            "password2": "correct-horse-battery",
            "giodo": "on",
            **data,
        }
        with patch("turnstile.fields.TurnstileField.clean", return_value="ok"):
            response = self.client.post(reverse(self.url), data)
        self.assertEqual(response.status_code, 302)
        return User.objects.get(username="john")

    def test_hidden_without_configuration(self):
        self.assertNotContains(self.client.get(reverse(self.url)), "newsletter")

    @enabled
    def test_not_selected_in_advance(self):
        form = self.client.get(reverse(self.url)).context["form"]
        self.assertFalse(form["newsletter"].value())
        self.assertFalse(form.fields["newsletter"].required)

    @enabled
    def test_label_is_translated_and_links_to_the_privacy_policy(self):
        response = self.client.get(reverse(self.url))
        self.assertContains(response, "Chcę otrzymywać newsletter")
        self.assertContains(
            response, '<a href="https://siecobywatelska.pl/polityka-prywatnosci">'
        )

    @enabled
    def test_saves_no_consent_if_not_selected(self):
        self.assertIsNone(self.sign_up().newsletter_consent_on)

    @enabled
    @patch(HTTP_POST, return_value=get_response(202))
    def test_subscribes_after_the_address_is_confirmed(self, post):
        with self.captureOnCommitCallbacks(execute=True):
            user = self.sign_up(newsletter="on")
        self.assertIsNotNone(user.newsletter_consent_on)
        post.assert_not_called()

        address = EmailAddress.objects.get(user=user)
        with self.captureOnCommitCallbacks(execute=True):
            address.set_verified()
            email_confirmed.send(None, request=None, email_address=address)
        post.assert_called_once()
        self.assertEqual(
            post.call_args.kwargs["json"],
            {"email": "john@example.com", "campaign": {"campaignId": "list"}},
        )
        user.refresh_from_db()
        self.assertIsNotNone(user.newsletter_subscribed_on)


@enabled
class NewsletterSubscriptionTestCase(TestCase):
    def setUp(self):
        self.user = UserFactory(newsletter_consent_on=now())

    def confirm(self, email):
        address = EmailAddress(user=self.user, email=email, verified=True)
        with self.captureOnCommitCallbacks(execute=True):
            email_confirmed.send(None, request=None, email_address=address)

    @patch(HTTP_POST, return_value=get_response(202))
    def test_ignores_another_address_of_the_user(self, post):
        self.confirm("other@example.com")
        post.assert_not_called()

    @patch(HTTP_POST, return_value=get_response(202))
    def test_subscribes_once(self, post):
        self.confirm(self.user.email)
        self.user.refresh_from_db()
        self.confirm(self.user.email)
        post.assert_called_once()

    @patch(HTTP_POST, return_value=get_response(202))
    def test_ignores_a_user_without_consent(self, post):
        User.objects.update(newsletter_consent_on=None)
        subscribe_to_newsletter(self.user.pk)
        post.assert_not_called()

    @patch(HTTP_POST, return_value=get_response(202))
    def test_subscribes_at_signup_if_the_address_is_already_confirmed(self, post):
        EmailAddress.objects.create(
            user=self.user, email=self.user.email, verified=True
        )
        with self.captureOnCommitCallbacks(execute=True):
            user_signed_up.send(None, request=None, user=self.user)
        post.assert_called_once()

    @patch(HTTP_POST, return_value=get_response(409))
    def test_accepts_an_address_already_on_the_list(self, post):
        subscribe_to_newsletter(self.user.pk)
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.newsletter_subscribed_on)

    @patch(HTTP_POST, return_value=get_response(500))
    def test_does_not_save_a_failed_subscription(self, post):
        with self.assertRaises(requests.HTTPError):
            subscribe_to_newsletter(self.user.pk)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.newsletter_subscribed_on)
