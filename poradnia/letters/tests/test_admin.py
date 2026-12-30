from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from test_plus import TestCase

from poradnia.letters.factories import AttachmentFactory, LetterFactory
from poradnia.letters.models import Letter
from poradnia.users.factories import UserFactory
from poradnia.utils.tests.mixins import AdminTestCaseMixin


class LetterAdminTestCase(AdminTestCaseMixin, TestCase):
    user_factory_cls = UserFactory
    factory_cls = LetterFactory
    model = Letter


@override_settings(LANGUAGE_CODE="pl")
@patch("poradnia.letters.admin.update_attachment_text_content_task.apply_async")
class EnqueueTextExtractionTestCase(TestCase):
    def setUp(self):
        self.client.force_login(UserFactory(is_staff=True, is_superuser=True))
        self.attachment = AttachmentFactory()

    def _run(self, model, action, pk):
        return self.client.post(
            reverse(f"admin:letters_{model}_changelist"),
            {"action": action, "_selected_action": [pk]},
            follow=True,
            headers={"accept-language": "pl"},
        )

    def test_message_for_attachments_is_translated(self, apply_async):
        response = self._run(
            "attachment", "enqueue_attachment_text_extraction", self.attachment.pk
        )
        self.assertContains(response, "tekstu z załączników: 1, co 20 sekund.")
        apply_async.assert_called_once()

    def test_message_for_letters_is_translated(self, apply_async):
        response = self._run(
            "letter",
            "enqueue_letter_attachments_text_extraction",
            self.attachment.letter_id,
        )
        self.assertContains(
            response, "tekstu z załączników: 1 (z listów: 1), co 20 sekund."
        )
        apply_async.assert_called_once()
