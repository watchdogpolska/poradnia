import re
from io import BytesIO
from unittest.mock import patch

from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from django.contrib import messages
from django.contrib.messages.storage import default_storage
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase, override_settings
from django.urls import resolve, reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from PIL import Image

from poradnia.cases.factories import CaseFactory
from poradnia.letters.factories import LetterFactory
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


class MobileAccountLayoutTests(TestCase):
    def setUp(self):
        cache.clear()
        self.login_url = reverse("account_login")
        self.password_url = reverse("account_change_password")

    def assertMobile(self, response):
        self.assertTemplateUsed(response, "mobile/account_manage.html")

    def assertDesktop(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertTemplateNotUsed(response, "mobile/shell.html")

    def test_one_click_switches_mobile_login_to_desktop(self):
        response = self.client.get(reverse("mobile:account_login"))
        desktop_url = f"{self.login_url}?widok=desktop"
        self.assertContains(response, f'href="{desktop_url}"')
        self.assertDesktop(self.client.get(desktop_url))
        self.assertDesktop(self.client.get(self.login_url))

    def test_desktop_page_ends_mobile_layout(self):
        for url in (reverse("home"), reverse("cases:list")):
            with self.subTest(url=url):
                self.client.get(reverse("mobile:account_login"))
                self.assertMobile(self.client.get(self.login_url))
                self.client.get(url)
                self.assertDesktop(self.client.get(self.login_url))

    def test_background_request_keeps_mobile_layout(self):
        self.client.get(reverse("mobile:account_login"))
        self.client.get(reverse("home"), headers={"sec-fetch-mode": "cors"})
        self.assertMobile(self.client.get(self.login_url))

    def test_switching_the_login_page_keeps_the_destination(self):
        response = self.client.get(reverse("mobile:account_login") + "?next=/sprawy/")
        self.assertContains(response, "?next=%2Fsprawy%2F&amp;widok=desktop")
        response = self.client.get(
            self.login_url + "?next=/mobile/sprawy/&widok=desktop"
        )
        self.assertContains(response, "/mobile/logowanie/?next=%2Fmobile%2Fsprawy%2F")
        for name, target in (
            ("mobile:signup", reverse("account_signup")),
            ("account_signup", reverse("mobile:signup")),
        ):
            with self.subTest(name=name):
                response = self.client.get(reverse(name) + "?next=/sprawy/")
                self.assertContains(response, f'href="{target}?next=%2Fsprawy%2F"')

    def test_password_change_after_desktop_login_uses_desktop_layout(self):
        user = UserFactory(password="a-Very-Str0ng-Pass")
        EmailAddress.objects.create(
            user=user, email=user.email, verified=True, primary=True
        )
        self.client.get(reverse("mobile:account_login"))
        self.client.get(reverse("home"))
        self.client.post(
            self.login_url, {"login": user.username, "password": "a-Very-Str0ng-Pass"}
        )
        self.assertIn("_auth_user_id", self.client.session)
        self.assertDesktop(self.client.get(self.password_url))

    def test_accessibility_mode_switch_keeps_mobile_layout(self):
        self.client.force_login(UserFactory())
        self.assertMobile(self.client.get(f"{self.password_url}?widok=mobile"))
        response = self.client.post(
            reverse("ui_mode_switch"),
            {"mode": "wcag", "next": self.password_url},
            follow=True,
        )
        self.assertMobile(response)
        self.assertContains(response, 'data-ui-mode="wcag"')

    def change_password(self, query=""):
        self.client.force_login(UserFactory(password="a-Very-Str0ng-Pass"))
        self.client.get(self.password_url + query)
        return self.client.post(
            self.password_url,
            {
                "oldpassword": "a-Very-Str0ng-Pass",
                "password1": "an0ther-Str0ng-Pass",
                "password2": "an0ther-Str0ng-Pass",
            },
        )

    def test_password_change_returns_to_mobile_profile(self):
        response = self.change_password("?widok=mobile")
        self.assertRedirects(
            response, reverse("mobile:profile"), fetch_redirect_response=False
        )

    def test_password_change_in_desktop_layout_stays_on_the_form(self):
        response = self.change_password()
        self.assertRedirects(response, self.password_url, fetch_redirect_response=False)

    def test_google_sign_in_has_no_login_message_in_mobile_layout(self):
        user = UserFactory()
        for name, shown in (("mobile:account_login", 0), ("account_login", 1)):
            with self.subTest(name=name):
                self.client.cookies.clear()
                self.client.get(reverse(name))
                request = RequestFactory().get(reverse("google_callback"))
                request.resolver_match = resolve(reverse("google_callback"))
                request.session = self.client.session
                request._messages = default_storage(request)
                get_adapter(request).add_message(
                    request,
                    messages.SUCCESS,
                    "account/messages/logged_in.txt",
                    {"user": user},
                )
                self.assertEqual(len(request._messages), shown)

    def test_google_sign_in_keeps_mobile_layout(self):
        for name in ("mobile:account_login", "mobile:signup"):
            with self.subTest(name=name):
                self.client.cookies.clear()
                self.client.get(reverse(name))
                self.client.get(reverse("google_callback"))
                self.assertMobile(self.client.get(self.login_url))

    def test_mobile_layout_does_not_repeat_the_page_title(self):
        response = self.client.get(f"{self.login_url}?widok=mobile")
        title = re.search(r"<title>(.*?)</title>", response.content.decode(), re.S)
        self.assertEqual(title[1].count("Zaloguj"), 1, title[1])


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
