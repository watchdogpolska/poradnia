import re

from allauth.account.models import EmailAddress
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from poradnia.cases.factories import CaseFactory
from poradnia.cases.models import Case
from poradnia.letters.factories import AttachmentFactory
from poradnia.users.factories import UserFactory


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
