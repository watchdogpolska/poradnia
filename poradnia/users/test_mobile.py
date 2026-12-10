import re
from io import BytesIO
from unittest.mock import patch

import yaml
from allauth.account.models import EmailAddress
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from factory.django import FileField
from guardian.shortcuts import assign_perm
from PIL import Image

from poradnia.cases.factories import CaseFactory
from poradnia.cases.models import Case
from poradnia.events.factories import EventFactory
from poradnia.judgements.factories import CourtCaseFactory, CourtFactory
from poradnia.judgements.models import CourtCase
from poradnia.letters.factories import AttachmentFactory, LetterFactory
from poradnia.letters.models import Letter
from poradnia.users.factories import UserFactory
from poradnia.users.models import User

turnstile_ok = patch("turnstile.fields.TurnstileField.validate", return_value=True)


def jpeg_bytes():
    buffer = BytesIO()
    Image.new("RGB", (8, 8), "navy").save(buffer, format="JPEG")
    return buffer.getvalue()


class MobileAccountTests(TestCase):
    def setUp(self):
        cache.clear()  # allauth rate-limit counters live in the cache
        self.user = UserFactory()
        self.primary = EmailAddress.objects.create(
            user=self.user, email=self.user.email, verified=True, primary=True
        )

    def open_mobile_email_management(self):
        self.client.force_login(self.user)
        url = reverse("account_email")
        return url, self.client.get(f"{url}?widok=mobile")

    def test_login_shows_single_mobile_password_reset_link(self):
        response = self.client.get(reverse("mobile:account_login"))
        reset_url = reverse("account_reset_password")
        self.assertContains(response, f'href="{reset_url}?widok=mobile"', count=1)
        self.assertNotContains(response, f'href="{reset_url}"')

    def test_email_management_shows_status_without_actions_for_verified_primary(self):
        _, response = self.open_mobile_email_management()
        self.assertTemplateUsed(response, "mobile/email_manage.html")
        self.assertNotContains(response, 'name="action_remove"')
        self.assertNotContains(response, 'name="action_primary"')
        self.assertNotContains(response, 'name="action_send"')
        self.assertNotContains(response, 'type="radio"')
        self.assertContains(response, "Potwierdzony")

    @override_settings(ACCOUNT_REAUTHENTICATION_TIMEOUT=0)
    def test_email_management_can_mark_only_non_primary_address_as_primary(self):
        self.primary.primary = False
        self.primary.save(update_fields=["primary"])
        url, _ = self.open_mobile_email_management()
        self.assertContains(self.client.get(url), 'name="action_primary"')
        response = self.client.post(
            url, {"email": self.primary.email, "action_primary": ""}
        )
        self.assertRedirects(response, url, fetch_redirect_response=False)
        self.primary.refresh_from_db()
        self.assertTrue(self.primary.primary)

    @override_settings(ACCOUNT_EMAIL_VERIFICATION_BY_CODE_ENABLED=False)
    def test_email_management_resend_keeps_pending_status(self):
        self.primary.verified = False
        self.primary.save(update_fields=["verified"])
        url, _ = self.open_mobile_email_management()
        response = self.client.post(
            url, {"email": self.primary.email, "action_send": ""}, follow=True
        )
        self.assertContains(response, "Niepotwierdzony")
        self.assertContains(response, "Wyślij link potwierdzający")
        self.primary.refresh_from_db()
        self.assertFalse(self.primary.verified)
        self.assertTrue(self.primary.primary)
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(ACCOUNT_REAUTHENTICATION_TIMEOUT=0)
    def test_email_management_rejects_removing_only_address(self):
        url, _ = self.open_mobile_email_management()
        address = self.primary.email
        response = self.client.post(url, {"email": address, "action_remove": ""})
        self.assertRedirects(response, url, fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, address)
        self.assertTrue(EmailAddress.objects.filter(pk=self.primary.pk).exists())
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(ACCOUNT_REAUTHENTICATION_TIMEOUT=0)
    def test_email_management_can_remove_secondary_address(self):
        secondary = EmailAddress.objects.create(
            user=self.user, email="second@example.com", verified=False
        )
        url, _ = self.open_mobile_email_management()
        response = self.client.post(
            url, {"email": secondary.email, "action_remove": ""}
        )
        self.assertRedirects(response, url, fetch_redirect_response=False)
        self.assertFalse(EmailAddress.objects.filter(pk=secondary.pk).exists())
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, self.primary.email)

    def test_mobile_layout_from_canonical_password_reset_url(self):
        reset_url = reverse("account_reset_password")
        response = self.client.get(f"{reset_url}?widok=mobile")
        self.assertTemplateUsed(response, "mobile/account_manage.html")
        self.assertContains(response, "Odzyskaj hasło")
        response = self.client.post(reset_url, {"email": self.user.email}, follow=True)
        self.assertTemplateUsed(response, "mobile/account_manage.html")
        self.assertContains(response, "Sprawdź pocztę")
        self.assertEqual(len(mail.outbox), 1)
        link = re.search(
            r"https?://[^/\s]+(/mobile/haslo/[^\s]+/)", mail.outbox[0].body
        )
        self.assertIsNotNone(link)
        response = self.client.get(link[1], follow=True)
        self.assertTemplateUsed(response, "mobile/account.html")
        self.assertContains(response, 'name="password1"')
        response = self.client.post(
            response.redirect_chain[-1][0],
            {"password1": "a-Very-Str0ng-Pass", "password2": "a-Very-Str0ng-Pass"},
            follow=True,
        )
        self.assertTemplateUsed(response, "mobile/notice.html")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("a-Very-Str0ng-Pass"))


class MobileCaseListStatusTests(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.cases = {
            status: CaseFactory(client=self.user, status=status)
            for status in (
                Case.STATUS.free,
                Case.STATUS.assigned,
                Case.STATUS.moderated,
                Case.STATUS.closed,
            )
        }
        self.client.force_login(self.user)

    def get_cases(self, status):
        response = self.client.get(reverse("mobile:cases"), {"status": status})
        self.assertEqual(response.status_code, 200)
        return response, {case.pk for case in response.context["object_list"]}

    def test_unassigned_shows_only_free_cases(self):
        response, shown = self.get_cases("unassigned")
        self.assertEqual(shown, {self.cases[Case.STATUS.free].pk})
        self.assertEqual(response.context["active_case_status"], "unassigned")

    def test_in_progress_shows_assigned_and_moderated_cases(self):
        _, shown = self.get_cases("in_progress")
        self.assertEqual(
            shown,
            {
                self.cases[Case.STATUS.assigned].pk,
                self.cases[Case.STATUS.moderated].pk,
            },
        )

    def test_status_counts_include_new_groups(self):
        response, _ = self.get_cases("open")
        counts = response.context["case_status_counts"]
        self.assertEqual(
            (counts["open"], counts["unassigned"], counts["in_progress"]), (3, 1, 2)
        )
        self.assertEqual(counts["closed"], 1)
        self.assertContains(response, "Nieprzydzielone (1)")
        self.assertContains(response, "W toku (2)")

    def test_unknown_status_falls_back_to_open(self):
        response, shown = self.get_cases("bogus")
        self.assertEqual(response.context["active_case_status"], "open")
        self.assertNotIn(self.cases[Case.STATUS.closed].pk, shown)

    def test_card_marks_cases_with_visible_attachments(self):
        free = self.cases[Case.STATUS.free]
        assigned = self.cases[Case.STATUS.assigned]
        AttachmentFactory(letter__case=free, letter__created_by=self.user)
        AttachmentFactory(letter__case=assigned, letter__status="staff")
        response, _ = self.get_cases("all")
        marked = {
            case.pk for case in response.context["object_list"] if case.has_attachments
        }
        self.assertEqual(marked, {free.pk})
        self.assertContains(response, "Sprawa ma załączniki", count=2)

    def test_case_thread_lists_attachments_by_file_name(self):
        case = self.cases[Case.STATUS.free]
        attachment = AttachmentFactory(letter__case=case, letter__created_by=self.user)
        response = self.client.get(reverse("mobile:case", kwargs={"pk": case.pk}))
        preview = reverse("mobile:attachment_preview", kwargs={"pk": attachment.pk})
        self.assertContains(response, f'href="{preview}"')
        self.assertContains(response, attachment.filename)
        self.assertNotContains(response, "Podgląd:")


class MobilePublicPagesTests(TestCase):
    def test_anonymous_pages_use_mobile_templates(self):
        pages = {
            "mobile:home": "mobile/home.html",
            "mobile:terms": "mobile/document_shell.html",
            "mobile:privacy": "mobile/document_shell.html",
            "mobile:accessibility_statement": "mobile/document_shell.html",
            "mobile:account_login": "mobile/account.html",
            "mobile:signup": "mobile/account.html",
            "mobile:account_reset_password": "mobile/account.html",
            "mobile:submitted": "mobile/notice.html",
            "mobile:new_case": "mobile/new_case.html",
        }
        for name, template in pages.items():
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, template)

    def test_home_offers_case_intake_and_donation(self):
        response = self.client.get(reverse("mobile:home"))
        self.assertTemplateUsed(response, "mobile/donation.html")
        self.assertContains(response, f'href="{reverse("mobile:new_case")}"')
        self.assertContains(response, f'href="{reverse("home")}"')

    def test_desktop_footer_links_to_mobile_counterpart(self):
        response = self.client.get(reverse("terms"))
        self.assertContains(response, f'href="{reverse("mobile:terms")}"')

    def test_private_pages_redirect_to_mobile_login(self):
        login = reverse("mobile:account_login")
        for url in (reverse("mobile:cases"), reverse("mobile:profile")):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertRedirects(
                    response, f"{login}?next={url}", fetch_redirect_response=False
                )


@override_settings(TURNSTILE_ENABLE=False)
class MobileSignupTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_signup_confirmation_link_stays_in_mobile_layout(self):
        response = self.client.post(
            reverse("mobile:signup"),
            {
                "first_name": "Jan",
                "last_name": "Kowalski",
                "username": "jan-mobile",
                "email": "jan-mobile@example.com",
                "password1": "a-Very-Str0ng-Pass",
                "password2": "a-Very-Str0ng-Pass",
                "giodo": "on",
            },
        )
        self.assertRedirects(
            response, reverse("mobile:signup_sent"), fetch_redirect_response=False
        )
        link = re.search(
            r"https?://[^/\s]+(/mobile/rejestracja/potwierdz/[^\s]+/)",
            mail.outbox[0].body,
        )
        self.assertIsNotNone(link)
        response = self.client.get(link[1])
        self.assertTemplateUsed(response, "mobile/account.html")
        response = self.client.post(link[1])
        self.assertRedirects(
            response, reverse("mobile:account_login"), fetch_redirect_response=False
        )
        self.assertTrue(
            EmailAddress.objects.get(email="jan-mobile@example.com").verified
        )


class MobileActivationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.register_by_email(
            email="mobile-activation@example.com", notify=False
        )

    @turnstile_ok
    def test_resend_sends_mobile_activation_link(self, _mock):
        uidb64 = urlsafe_base64_encode(force_bytes(self.user.pk))
        response = self.client.post(
            reverse("mobile:activate-resend", kwargs={"uidb64": uidb64}),
            {"turnstile": "ok"},
        )
        self.assertRedirects(
            response, reverse("mobile:account_login"), fetch_redirect_response=False
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/mobile/aktywuj/", mail.outbox[0].body)

    def test_activation_sets_password_and_opens_mobile_cases(self):
        url = self.user.get_activation_path(mobile=True)
        self.assertTrue(url.startswith("/mobile/aktywuj/"))
        response = self.client.get(url, follow=True)
        self.assertTemplateUsed(response, "mobile/account.html")
        response = self.client.post(
            response.redirect_chain[-1][0] if response.redirect_chain else url,
            {
                "new_password1": "a-Very-Str0ng-Pass",
                "new_password2": "a-Very-Str0ng-Pass",
            },
        )
        self.assertRedirects(
            response, reverse("mobile:cases"), fetch_redirect_response=False
        )
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("a-Very-Str0ng-Pass"))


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


class MobileCaseTests(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.case = CaseFactory(client=self.user, name="Sprawa  <b>testowa</b>")
        self.letter = LetterFactory(
            case=self.case, created_by=self.user, text="Treść mojego pisma"
        )
        self.attachment = AttachmentFactory(letter=self.letter)
        LetterFactory(
            case=self.case,
            created_by=UserFactory(is_staff=True),
            status=Letter.STATUS.staff,
            text="Notatka zespołu",
        )
        EventFactory(case=self.case, public=True, text="Termin w sądzie")
        self.signature = CourtCaseFactory(case=self.case, created_by=self.user)
        self.client.force_login(self.user)

    def get(self, name, **kwargs):
        kwargs = kwargs or {"pk": self.case.pk}
        return self.client.get(reverse(name, kwargs=kwargs))

    def test_case_page_links_reply_export_and_signature(self):
        response = self.get("mobile:case")
        self.assertTemplateUsed(response, "mobile/case.html")
        for name, kwargs in (
            ("mobile:reply", {"case_pk": self.case.pk}),
            ("mobile:add_signature", {"case_pk": self.case.pk}),
            ("mobile:case_export", {"pk": self.case.pk}),
        ):
            self.assertContains(response, f'href="{reverse(name, kwargs=kwargs)}"')
        self.assertContains(response, self.signature.signature)
        self.assertNotContains(response, "Notatka zespołu")

    def test_export_downloads_markdown_with_frontmatter(self):
        response = self.get("mobile:case_export")
        self.assertEqual(response["Content-Type"], "text/markdown; charset=utf-8")
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="sprawa-{self.case.pk}.md"',
        )
        self.assertEqual(response["Cache-Control"], "private, no-store")
        body = response.content.decode()
        _, frontmatter, markdown = body.split("---\n", 2)
        data = yaml.safe_load(frontmatter)
        self.assertEqual(data["case_id"], self.case.pk)
        self.assertEqual(data["client"], self.user.get_nicename())
        self.assertNotIn("handled", data)
        self.assertEqual(
            [entry["signature"] for entry in data["court_signatures"]],
            [self.signature.signature],
        )
        messages = [r for r in data["records"] if r["type"] == "message"]
        self.assertEqual([m["text"] for m in messages], ["Treść mojego pisma"])
        self.assertEqual(
            messages[0]["attachments"][0]["name"], self.attachment.filename
        )
        self.assertIn(
            f"# Sprawa #{self.case.pk} — Sprawa &lt;b&gt;testowa&lt;/b&gt;", markdown
        )
        self.assertIn("    Treść mojego pisma", markdown)
        self.assertIn("## Termin", markdown)
        self.assertIn(f"    {self.attachment.filename}", markdown)
        self.assertNotIn("Notatka zespołu", body)

    def test_export_text_preview_is_inline_plain_text(self):
        response = self.get("mobile:case_export_text")
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")
        self.assertTrue(response["Content-Disposition"].startswith("inline;"))

    def test_staff_export_includes_team_fields(self):
        staff = UserFactory(is_staff=True)
        assign_perm("can_view", staff, self.case)
        self.client.force_login(staff)
        data = yaml.safe_load(
            self.get("mobile:case_export").content.decode().split("---\n", 2)[1]
        )
        self.assertIn("handled", data)
        self.assertIn("Notatka zespołu", [r.get("text") for r in data["records"]])

    def test_export_of_foreign_case_is_denied(self):
        self.client.force_login(UserFactory())
        self.assertEqual(self.get("mobile:case_export").status_code, 403)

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

    def test_add_signature_returns_to_case(self):
        url = reverse("mobile:add_signature", kwargs={"case_pk": self.case.pk})
        self.assertTemplateUsed(self.client.get(url), "mobile/court_case.html")
        court = CourtFactory()
        response = self.client.post(
            url, {"court": court.pk, "signature": "II SAB/Wa 1/26"}
        )
        self.assertRedirects(
            response,
            reverse("mobile:case", kwargs={"pk": self.case.pk}),
            fetch_redirect_response=False,
        )
        self.assertTrue(
            CourtCase.objects.filter(
                case=self.case, signature="II SAB/Wa 1/26"
            ).exists()
        )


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


class MobileProfileTests(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.client.force_login(self.user)
        self.url = reverse("mobile:profile")

    def set_picture(self, user):
        user.picture = SimpleUploadedFile("avatar.jpg", jpeg_bytes())
        user.save()

    def test_profile_update(self):
        self.assertTemplateUsed(self.client.get(self.url), "mobile/profile.html")
        response = self.client.post(
            self.url, {"first_name": "Anna", "last_name": "Nowak"}, follow=True
        )
        self.assertRedirects(response, self.url)
        self.assertContains(response, "Zapisano dane profilu.")
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Anna")

    def test_avatar_shown_and_removed(self):
        self.set_picture(self.user)
        response = self.client.get(self.url)
        self.assertTrue(response.context["avatar_filename"].startswith("avatar"))
        avatar = self.client.get(
            reverse("mobile:profile_avatar", kwargs={"user_pk": self.user.pk})
        )
        self.assertEqual(avatar["Content-Type"], "image/jpeg")
        response = self.client.post(self.url, {"action": "remove-avatar"})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertFalse(self.user.picture)

    def test_avatar_of_case_participant_only(self):
        staff = UserFactory(is_staff=True)
        self.set_picture(staff)
        case = CaseFactory(client=self.user)
        LetterFactory(case=case, created_by=staff)
        url = reverse(
            "mobile:case_avatar", kwargs={"case_pk": case.pk, "user_pk": staff.pk}
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        other_case = CaseFactory(client=self.user)
        url = reverse(
            "mobile:case_avatar",
            kwargs={"case_pk": other_case.pk, "user_pk": staff.pk},
        )
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(
            self.client.get(
                reverse("mobile:profile_avatar", kwargs={"user_pk": staff.pk})
            ).status_code,
            404,
        )

    def test_avatar_without_picture_is_not_found(self):
        self.user.picture = None
        self.user.save(update_fields=["picture"])
        response = self.client.get(
            reverse("mobile:profile_avatar", kwargs={"user_pk": self.user.pk})
        )
        self.assertEqual(response.status_code, 404)
