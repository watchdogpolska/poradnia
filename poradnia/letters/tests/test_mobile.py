from io import BytesIO
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from factory.django import FileField
from PIL import Image

from poradnia.cases.factories import CaseFactory
from poradnia.cases.models import Case
from poradnia.letters.factories import AttachmentFactory, LetterFactory
from poradnia.letters.models import Attachment, Letter
from poradnia.users.factories import UserFactory

turnstile_ok = patch("turnstile.fields.TurnstileField.validate", return_value=True)


def jpeg_bytes():
    buffer = BytesIO()
    Image.new("RGB", (8, 8), "navy").save(buffer, format="JPEG")
    return buffer.getvalue()


@turnstile_ok
class MobileNewCaseTests(TestCase):
    def setUp(self):
        cache.clear()
        self.url = reverse("mobile:new_case")
        self.data = {
            "newcase-name": "Brak odpowiedzi na wniosek",
            "newcase-text": "Urząd nie odpowiedział w terminie.",
            "newcase-giodo": "on",
            "turnstile": "ok",
        }

    def test_mobile_labels(self, _mock):
        response = self.client.get(self.url)
        form = response.context["form"]
        self.assertEqual(form.fields["name"].label, "Temat sprawy")
        self.assertEqual(form.fields["text"].label, "Opisz sprawę")
        self.assertTemplateUsed(response, "mobile/attachments.html")

    def test_anonymous_submission_sends_mobile_activation_link(self, _mock):
        response = self.client.post(
            self.url, {**self.data, "newcase-email_registration": "new@example.com"}
        )
        self.assertRedirects(
            response, reverse("mobile:submitted"), fetch_redirect_response=False
        )
        self.assertTrue(Case.objects.filter(name=self.data["newcase-name"]).exists())
        bodies = "\n".join(message.body for message in mail.outbox)
        self.assertIn("/mobile/aktywuj/", bodies)

    def test_anonymous_submission_for_existing_account_looks_the_same(self, _mock):
        UserFactory(email="known@example.com")
        response = self.client.post(
            self.url, {**self.data, "newcase-email_registration": "known@example.com"}
        )
        self.assertRedirects(
            response, reverse("mobile:submitted"), fetch_redirect_response=False
        )
        self.assertFalse(Case.objects.filter(name=self.data["newcase-name"]).exists())

    def test_logged_in_submission_opens_the_new_case(self, _mock):
        user = UserFactory()
        self.client.force_login(user)
        response = self.client.post(
            self.url,
            {
                **self.data,
                "file_field": SimpleUploadedFile("wniosek.pdf", b"%PDF-1.4 test"),
            },
        )
        case = Case.objects.get(name=self.data["newcase-name"])
        self.assertRedirects(
            response,
            reverse("mobile:case", kwargs={"pk": case.pk}),
            fetch_redirect_response=False,
        )
        self.assertEqual(case.client, user)
        attachment = Attachment.objects.get(letter__case=case)
        with attachment.attachment.open() as uploaded:
            self.assertEqual(uploaded.read(), b"%PDF-1.4 test")


class MobileCaseTests(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.case = CaseFactory(client=self.user, name="Sprawa  <b>testowa</b>")
        self.client.force_login(self.user)

    def test_reply_adds_letter_and_returns_to_case(self):
        url = reverse("mobile:reply", kwargs={"case_pk": self.case.pk})
        response = self.client.get(url)
        self.assertTemplateUsed(response, "mobile/reply.html")
        self.assertEqual(response.context["form"].fields["html"].initial, "")
        response = self.client.post(
            url,
            {"name": "Odp", "html": "<p>Dziękuję za pomoc</p>", "send": "send"},
        )
        self.assertRedirects(
            response,
            reverse("mobile:case", kwargs={"pk": self.case.pk}),
            fetch_redirect_response=False,
        )
        self.assertTrue(
            Letter.objects.filter(case=self.case, text__contains="Dziękuję").exists()
        )

    def test_own_letter_is_shown_in_full(self):
        signature = f"<b>{self.user.get_nicename()}</b>"
        letter = LetterFactory(
            case=self.case,
            created_by=self.user,
            html=f"<p>Dzień dobry<br><br>{signature}<br></p>",
        )
        response = self.client.get(reverse("mobile:case", kwargs={"pk": self.case.pk}))
        self.assertContains(response, signature)
        self.assertContains(response, letter.sanitized_html())

    def test_own_plain_text_letter_shows_its_signature(self):
        LetterFactory(
            case=self.case,
            created_by=self.user,
            html="",
            text="Dzień dobry",
            signature="Podpis z e-maila",
        )
        response = self.client.get(reverse("mobile:case", kwargs={"pk": self.case.pk}))
        self.assertContains(response, "Podpis z e-maila")


class MobileAttachmentPreviewTests(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.case = CaseFactory(client=self.user)
        self.client.force_login(self.user)

    def attachment(self, name, data, **letter):
        return AttachmentFactory(
            letter__case=self.case,
            letter__created_by=self.user,
            attachment=FileField(filename=name, data=data),
            **{f"letter__{key}": value for key, value in letter.items()},
        )

    def preview(self, attachment, inline=False):
        name = (
            "mobile:attachment_preview_file" if inline else "mobile:attachment_preview"
        )
        return self.client.get(reverse(name, kwargs={"pk": attachment.pk}))

    def test_image_preview_page_and_file(self):
        attachment = self.attachment("skan.jpg", jpeg_bytes())
        response = self.preview(attachment)
        self.assertTemplateUsed(response, "mobile/attachment_preview.html")
        self.assertEqual(response.context["preview_type"], "image")
        response = self.preview(attachment, inline=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")

    def test_pdf_and_markdown_are_served_inline(self):
        for name, data, content_type in (
            ("pismo.pdf", b"%PDF-1.4 test", "application/pdf"),
            ("notatka.md", b"# Notatka", "text/plain; charset=utf-8"),
        ):
            with self.subTest(name=name):
                response = self.preview(self.attachment(name, data), inline=True)
                self.assertEqual(response["Content-Type"], content_type)

    def test_file_with_wrong_signature_is_not_served(self):
        response = self.preview(self.attachment("fake.pdf", b"MZ not a pdf"), True)
        self.assertEqual(response.status_code, 404)

    def test_fake_webp_is_not_served(self):
        response = self.preview(self.attachment("x.webp", b"RIFF0000AVI "), True)
        self.assertEqual(response.status_code, 404)

    def test_unsupported_type_has_page_but_no_inline_file(self):
        attachment = self.attachment("umowa.docx", b"PK\x03\x04")
        response = self.preview(attachment)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["preview_type"], "")
        self.assertEqual(self.preview(attachment, inline=True).status_code, 404)

    def test_hidden_and_foreign_attachments_are_not_found(self):
        draft = self.attachment("projekt.pdf", b"%PDF-1.4", status=Letter.STATUS.staff)
        foreign = AttachmentFactory()
        for attachment in (draft, foreign):
            with self.subTest(attachment=attachment.filename):
                self.assertEqual(self.preview(attachment).status_code, 404)
