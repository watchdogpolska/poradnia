import json
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from poradnia.cases.models import Case
from poradnia.letters.models import Letter
from poradnia.letters.settings import LETTER_RECEIVE_SECRET
from poradnia.letters.views.cbv import ReceiveEmailView
from poradnia.template_mail.utils import TemplateKey, TemplateMailManager
from poradnia.users.factories import StaffFactory, UserFactory
from poradnia.users.models import User

SEND = "django.core.mail.message.EmailMultiAlternatives.send"


@override_settings(NOTIFY_AUTHOR=False)
@patch.object(Letter, "enqueue_new_case_pipeline")
class ReceiveEmailTransactionTestCase(TransactionTestCase):
    """TransactionTestCase, as TestCase never commits a transaction."""

    def setUp(self):
        for _ in range(2):
            StaffFactory(notify_new_case=True, notify_unassigned_letter=True)
        self.client.raise_request_exception = False

    def _post(self):
        address = f"user-b@{settings.PORADNIA_EMAIL_DOMAIN}"
        manifest = {
            "headers": {
                "from": ["new-user@example.com"],
                "subject": "Subject",
                "to": [address],
                "to+": [address],
            },
            "text": {"content": "Text", "quote": ""},
        }
        return self.client.post(
            f"{reverse('letters:webhook')}?secret={LETTER_RECEIVE_SECRET}",
            data={
                "manifest": SimpleUploadedFile(
                    "manifest.json", json.dumps(manifest).encode()
                ),
                "eml": SimpleUploadedFile(
                    "a.eml", b"Subject: a\n\nText", content_type="message/rfc822"
                ),
            },
        )

    def test_success_saves_the_letter_and_sends_mail(self, pipeline):
        self.assertEqual(self._post().status_code, 200)
        self.assertEqual(Letter.objects.count(), 1)
        self.assertGreater(len(mail.outbox), 1)

    def test_error_undoes_everything_and_sends_nothing(self, pipeline):
        with patch.object(
            ReceiveEmailView, "enqueue_letter_processing", side_effect=RuntimeError
        ):
            self.assertEqual(self._post().status_code, 500)
        self.assertFalse(Letter.objects.exists())
        self.assertFalse(Case.objects.exists())
        self.assertFalse(User.objects.filter(email="new-user@example.com").exists())
        # Only the error report for the admins, which Django sends itself.
        self.assertEqual([m for m in mail.outbox if "Template" in m.extra_headers], [])

    def test_mail_is_sent_after_the_letter_is_saved(self, pipeline):
        states = []

        def send(message, fail_silently=False):
            states.append(connection.in_atomic_block)

        with patch(SEND, autospec=True, side_effect=send):
            self._post()
        self.assertTrue(states)
        self.assertFalse(any(states))

    def test_failed_mail_does_not_lose_the_letter_or_other_mail(self, pipeline):
        with (
            patch(SEND, side_effect=OSError("mail server is down")) as send,
            self.assertLogs("poradnia.template_mail.utils", "ERROR"),
        ):
            self.assertEqual(self._post().status_code, 200)
        self.assertGreater(send.call_count, 1)
        self.assertEqual(Letter.objects.count(), 1)


@patch("turnstile.fields.TurnstileField.validate", return_value=True)
@patch.object(Letter, "enqueue_new_case_pipeline")
class FailedMailNoticeTestCase(TransactionTestCase):
    notice = "Nie udało się wysłać do Ciebie wiadomości e-mail"

    def setUp(self):
        self.staff = StaffFactory(notify_new_case=True, notify_unassigned_letter=True)

    def add_case(self, fails_for=None, **data):
        """Report a case while mail to one address fails, return the next page."""
        sent = []

        def send(message, fail_silently=False):
            sent.extend(email.lower() for email in message.to)
            if fails_for and fails_for.lower() in sent[-len(message.to) :]:
                raise OSError("mail server is down")

        data = {
            "newcase-name": "Subject",
            "newcase-text": "Text",
            "turnstile": "valid",
            **data,
        }
        with patch(SEND, autospec=True, side_effect=send):
            response = self.client.post(reverse("letters:add"), data, follow=True)
        self.assertEqual(response.status_code, 200)
        if fails_for:
            self.assertIn(fails_for.lower(), sent)
        return response

    def add_anonymous_case(self, email, fails_for):
        return self.add_case(
            fails_for, **{"newcase-email_registration": email, "newcase-giodo": "on"}
        )

    def test_anonymous_sees_that_mail_to_them_failed(self, *mocks):
        page = self.add_anonymous_case("New@example.com", "New@example.com")
        self.assertContains(page, self.notice)
        self.assertEqual(Case.objects.count(), 1)

    def test_notice_does_not_reveal_an_existing_account(self, *mocks):
        user = UserFactory()
        self.assertContains(
            self.add_anonymous_case(user.email, user.email), self.notice
        )
        self.assertFalse(Case.objects.exists())

    def test_client_sees_that_mail_to_them_failed(self, *mocks):
        user = UserFactory()
        self.client.force_login(user)
        self.assertContains(self.add_case(user.email), self.notice)

    def test_client_does_not_see_that_mail_to_staff_failed(self, *mocks):
        self.client.force_login(UserFactory())
        with self.assertLogs("poradnia.template_mail.utils", "ERROR"):
            page = self.add_case(self.staff.email)
        self.assertNotContains(page, self.notice)

    def test_no_notice_when_mail_is_sent(self, *mocks):
        self.client.force_login(UserFactory())
        self.assertNotContains(self.add_case(), self.notice)

    def test_resending_a_link_does_not_reveal_the_account(self, *mocks):
        user = User.objects.register_by_email("new@example.com", notify=False)
        url = reverse(
            "users:activate-resend",
            kwargs={"uidb64": urlsafe_base64_encode(force_bytes(user.pk))},
        )
        with (
            patch(SEND, side_effect=OSError("mail server is down")) as send,
            self.assertLogs("poradnia.template_mail.utils", "ERROR"),
        ):
            page = self.client.post(url, {"turnstile": "valid"}, follow=True)
        send.assert_called_once()
        self.assertNotContains(page, self.notice)


class TestRunnerTestCase(TestCase):
    def test_test_case_sends_mail_at_once(self):
        """Without it, tests that no mail is sent would always pass."""
        TemplateMailManager.send(
            TemplateKey.USER_EXISTING_CASE_ATTEMPT, recipient_list=["a@example.com"]
        )
        self.assertEqual(len(mail.outbox), 1)
