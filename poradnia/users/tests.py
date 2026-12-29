import re
from datetime import datetime, timedelta
from hashlib import md5
from importlib import import_module
from io import StringIO
from unittest.mock import patch
from urllib.parse import quote

from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from allauth.core import context
from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
from allauth.mfa.totp.internal.auth import (
    TOTP,
    format_hotp_value,
    generate_totp_secret,
    hotp_value,
    yield_hotp_counters_from_time,
)
from allauth.socialaccount.adapter import get_adapter as get_social_adapter
from allauth.socialaccount.internal.flows.login import complete_login
from allauth.socialaccount.models import SocialAccount
from django.apps import apps
from django.conf import settings
from django.contrib.admin import helpers
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.core import mail
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import RequestFactory, override_settings
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.html import escape
from django.utils.http import urlsafe_base64_encode
from guardian.shortcuts import assign_perm, get_perms
from guardian.utils import get_anonymous_user
from test_plus.test import TestCase

from poradnia.advicer.factories import AdviceFactory
from poradnia.cases.factories import CaseFactory
from poradnia.cases.models import Case
from poradnia.users.admin import IsSpamUserFilter
from poradnia.users.factories import StaffFactory, UserFactory
from poradnia.users.forms import (
    TranslatedManageObjectPermissionForm,
    TranslatedUserObjectPermissionsForm,
    UserForm,
)
from poradnia.users.models import User
from poradnia.users.templatetags.users_tags import get_avatar_url
from poradnia.users.tokens import (
    AccountActivationTokenGenerator,
    account_activation_token,
)
from poradnia.users.views import UserAutocomplete
from poradnia.utils.tests.mixins import AdminTestCaseMixin

from .factories import UserFactory


class UserTestCase(TestCase):
    def test_get_user_by_get_by_email_or_create(self):
        self.assertEqual(User.objects.count(), 1)
        new_user = User.objects.get_by_email_or_create("sarah@example.com")
        self.assertEqual(User.objects.count(), 2)
        get_user = User.objects.get_by_email_or_create("sarah@example.com")
        self.assertEqual(new_user, get_user)
        self.assertEqual(User.objects.count(), 2)

    def _create_user(self, email, username):
        unique_username = User.objects.email_to_unique_username(email)
        self.assertEqual(username, unique_username)
        User.objects.create_user(email=email, username=username)

    def test_email_to_username(self):
        print("Testing example0@example.com user creation")
        self._create_user("example0@example.com", "example__example_com")
        for i in range(1, 9):
            print(f"Testing example{i}@example.com user creation")
            self._create_user(f"example{i}@example.com", f"example__example_com-{i}")
        with self.assertRaises(ValueError):
            print("Testing example9@example.com user creation")
            self._create_user("example9@example.com", "example__example_com-9")

    def test_login_email(self):  # Test for regresion #204
        max_length = User._meta.get_field("username").max_length
        email = "very-long-email-which-make-broken-username@example.com"
        self.assertLessEqual(
            len(User.objects.email_to_unique_username(email)), max_length
        )

    def test_has_picture(self):
        self.assertTrue(UserFactory().picture)

    def test_has_codename(self):
        self.assertTrue(UserFactory().codename)

    def test_get_codename(self):
        self.assertEqual(User(username="X", codename="ELA").get_codename(), "ELA")
        self.assertEqual(User(username="X").get_codename(), "X")

    def test_get_nicename(self):
        self.assertEqual(
            User(username="X", first_name="John", last_name="Smith").get_codename(),
            "John Smith",
        )
        self.assertEqual(User(username="X").get_codename(), "X")

    def test_created_on(self):
        now = timezone.now()
        created_on = UserFactory().created_on
        diff_seconds = (created_on - now).total_seconds()
        self.assertLess(diff_seconds, 5)  # allow small latency


class GetAvatarUrlTestCase(TestCase):
    def test_uses_uploaded_picture_thumbnail_when_present(self):
        user = UserFactory()
        self.assertIn(".jpg", get_avatar_url(user))

    def test_falls_back_to_gravatar_url_when_no_picture(self):
        user = UserFactory.build(picture=None, email="jan@example.com")
        expected_hash = md5(b"jan@example.com").hexdigest()
        url = get_avatar_url(user, width=100)
        self.assertTrue(url.startswith("https://secure.gravatar.com/avatar/"))
        self.assertIn(expected_hash, url)
        self.assertIn("s=100", url)


class UserQuerySetTestCase(TestCase):
    def test_for_user_manager(self):
        UserFactory()
        u1 = UserFactory()
        u2 = UserFactory(is_staff=True)
        u3 = UserFactory(is_staff=True, is_superuser=True)
        self.assertEqual(
            User.objects.for_user(u1).registered().count(), 3
        )  # self + 2 staff
        self.assertEqual(
            User.objects.for_user(u2).registered().count(), 2
        )  # 2 staff with self
        self.assertEqual(User.objects.for_user(u3).registered().count(), 4)  # all

    def test_for_user_manager_with_client_for_staff(self):
        """
        Client (User) should be visible to the staff who handles his case
        """
        client = UserFactory()
        actor = UserFactory(is_staff=True)
        case = CaseFactory(client=client)

        self.assertEqual(User.objects.for_user(actor).filter(pk=client.pk).count(), 0)
        assign_perm("cases.can_view", actor, case)
        self.assertEqual(User.objects.for_user(actor).filter(pk=client.pk).count(), 1)

    def test_for_user_manager_with_client_for_user(self):
        """
        A user must be a staff to see other users, even if they have access other client cases
        """
        client = UserFactory()
        actor = UserFactory()
        case = CaseFactory(client=client)

        self.assertEqual(User.objects.for_user(actor).filter(pk=client.pk).count(), 0)
        assign_perm("cases.can_view", actor, case)
        self.assertEqual(User.objects.for_user(actor).filter(pk=client.pk).count(), 0)

    def test_with_case_count(self):
        user = UserFactory()
        CaseFactory.create_batch(size=25, client=user)
        self.assertEqual(User.objects.with_case_count().get(pk=user.pk).case_count, 25)
        self.assertEqual(
            User.objects.with_case_count().get(pk=UserFactory().pk).case_count, 0
        )

    def test_with_case_count_assigned(self):
        user = UserFactory()
        self.assertEqual(
            User.objects.with_case_count_assigned().get(pk=user.pk).case_assigned_sum, 0
        )

        SIZE_PATTERN = [
            (1, Case.STATUS.free),
            (2, Case.STATUS.assigned),
            (3, Case.STATUS.closed),
        ]
        for size, status in SIZE_PATTERN:
            for obj in CaseFactory.create_batch(size=size, status=status):
                assign_perm("cases.can_view", user, obj)
        user = User.objects.with_case_count_assigned().get(pk=user.pk)
        self.assertEqual(user.case_assigned_free, 1)
        self.assertEqual(user.case_assigned_active, 2)
        self.assertEqual(user.case_assigned_closed, 3)
        self.assertEqual(user.case_assigned_sum, 6)

        SIZE_PATTERN_UPDATED = [
            (4, Case.STATUS.free),
            (5, Case.STATUS.assigned),
            (6, Case.STATUS.closed),
        ]
        for size, status in SIZE_PATTERN_UPDATED:
            for obj in CaseFactory.create_batch(size=size, status=status):
                assign_perm("cases.can_view", user, obj)
        user_updated = User.objects.with_case_count_assigned().get(pk=user.pk)
        self.assertEqual(user_updated.case_assigned_free, 5)
        self.assertEqual(user_updated.case_assigned_active, 7)
        self.assertEqual(user_updated.case_assigned_closed, 9)
        self.assertEqual(user_updated.case_assigned_sum, 21)

    def _register_by_email_count(self, notify, count):
        u = User.objects.register_by_email(email="sarah@example.com", notify=notify)
        self.assertEqual(len(mail.outbox), count)
        self.assertEqual(User.objects.get(email="sarah@example.com"), u)

    def test_register_by_email_no_notify(self):
        self._register_by_email_count(notify=True, count=1)

    def test_register_by_email_notify(self):
        self._register_by_email_count(notify=False, count=0)

    def test_spam_excludes_protected_users(self):
        spam = UserFactory()
        advice = AdviceFactory()
        protected = [
            UserFactory(is_staff=True),
            UserFactory(is_superuser=True),
            UserFactory(username=settings.JUDGEMENT_BOT_USERNAME),
            UserFactory(username=settings.AI_ASSISTANT_USERNAME),
            get_anonymous_user(),
            advice.advicer,
            advice.created_by,
        ]
        spam_pks = set(User.objects.spam().values_list("pk", flat=True))
        self.assertIn(spam.pk, spam_pks)
        for user in protected:
            self.assertNotIn(user.pk, spam_pks, user)

    def test_spam_admin_filter_matches_queryset(self):
        UserFactory()
        UserFactory(is_staff=True)
        UserFactory(username=settings.AI_ASSISTANT_USERNAME)

        def filtered(value):
            spam_filter = IsSpamUserFilter(None, {"is_spam_user": [value]}, User, None)
            qs = spam_filter.queryset(None, User.objects.all())
            return set(qs.values_list("pk", flat=True))

        spam_pks = set(User.objects.spam().values_list("pk", flat=True))
        all_pks = set(User.objects.values_list("pk", flat=True))
        self.assertEqual(filtered("yes"), spam_pks)
        self.assertEqual(filtered("no"), all_pks - spam_pks)


class UserFormTestCase(TestCase):
    def test_has_avatar(self):
        self.assertIn("picture", UserForm().fields)

    def test_codename_visibility(self):
        # Show for staff
        self.assertIn("codename", UserForm(instance=UserFactory(is_staff=True)).fields)
        # Non-show for non-staff
        self.assertNotIn(
            "codename", UserForm(instance=UserFactory(is_staff=False)).fields
        )
        # Non show for new object
        self.assertNotIn("codename", UserForm().fields)


class UserDetailViewTestCase(TestCase):
    def setUp(self):
        self.object = UserFactory(is_staff=False)
        self.url = self.object.get_absolute_url()
        self.client_filter_url = (
            reverse("cases:list") + "?client=" + str(self.object.pk)
        )
        self.permission_filter_url = (
            reverse("cases:list") + "?permission=" + str(self.object.pk)
        )

    def test_no_redirect_loop_if_no_auth(self):
        resp = self.client.get(self.url, follow=True)
        self.assertLess(len(resp.redirect_chain), 1)
        self.assertEqual(resp.status_code, 403)

    def test_can_view_self(self):
        self.client.login(username=self.object.username, password="pass")
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)

    def test_generic_user_info_without_permission(self):
        user = UserFactory()
        self.client.login(username=user.username, password="pass")
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("info", resp.url)

    def test_has_permission_to_view(self):
        user = UserFactory()
        assign_perm("users.can_view_other", user)
        self.client.login(username=user.username, password="pass")
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)

    def test_has_link_to_self_assigned_cases(self):
        self.client.login(username=self.object.username, password="pass")
        resp = self.client.get(self.url)
        self.assertContains(resp, self.client_filter_url)
        self.assertNotContains(resp, self.permission_filter_url)

    def test_has_link_to_user_assigned_cases(self):
        user = UserFactory()
        assign_perm("users.can_view_other", user)
        assign_perm("cases.can_assign", user)
        self.client.login(username=user.username, password="pass")
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.client_filter_url)
        self.assertContains(resp, self.permission_filter_url)


class UserListViewTestCase(TestCase):
    url = reverse_lazy("users:list")

    def setUp(self):
        self.user_list = UserFactory.create_batch(size=1, is_staff=False)
        self.staff_list = UserFactory.create_batch(size=1, is_staff=True)
        self.object_list = self.user_list + self.staff_list

    def test_permission_access_and_filter(self):
        self.client.login(username=UserFactory().username, password="pass")
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)

        self.client.login(username=UserFactory(is_staff=True).username, password="pass")
        resp = self.client.get(self.url)
        self.assertContains(resp, self.staff_list[0].username)
        self.assertNotContains(resp, self.user_list[0].username)

        user = UserFactory(is_staff=True)
        assign_perm("users.can_view_other", user)
        self.client.login(username=user.username, password="pass")
        resp = self.client.get(self.url)
        self.assertContains(resp, self.object_list[0].username)
        self.assertContains(resp, self.object_list[0].username)

    def test_contains_filter(self):
        self.client.login(username=UserFactory(is_staff=True).username, password="pass")
        resp = self.client.get(self.url)
        self.assertIn("filter", resp.context)

    def get_view(self, **kwargs):
        return self.client.get(self.url, data=kwargs).context_data["view"]

    def test_get_is_staff_choice(self):
        self.client.login(username=UserFactory(is_staff=True).username, password="pass")
        self.assertEqual(self.get_view().get_is_staff_choice(), 0)  # Default
        self.assertEqual(
            self.get_view(is_staff="a").get_is_staff_choice(), 0
        )  # Non-num
        self.assertEqual(
            self.get_view(is_staff="5").get_is_staff_choice(), 0
        )  # Too large
        self.assertEqual(self.get_view(is_staff=1).get_is_staff_choice(), 1)  # Correct

    def _test_get_queryset(self, iss, **kwargs):
        qs = self.get_view(**kwargs).get_queryset()
        qs = qs.filter(pk=UserFactory(is_staff=iss).pk)
        return qs.exists()

    def test_get_queryset_is_staff_choice(self):
        self.client.login(
            username=UserFactory(is_staff=True, is_superuser=True).username,
            password="pass",
        )
        # 0 - _
        self.assertTrue(self._test_get_queryset(iss=True))
        self.assertTrue(self._test_get_queryset(iss=False))
        # 1 - is_staff=True
        self.assertTrue(self._test_get_queryset(iss=True, is_staff="1"))
        self.assertFalse(self._test_get_queryset(iss=False, is_staff="1"))
        # 2 - is_staff=False
        self.assertTrue(self._test_get_queryset(iss=False, is_staff="2"))
        self.assertFalse(self._test_get_queryset(iss=True, is_staff="2"))

    def test_get_context_data_is_staff(self):
        self.client.login(
            username=UserFactory(is_staff=True, is_superuser=True).username,
            password="pass",
        )
        resp = self.client.get(self.url, data={"is_staff": 1})
        context_data = resp.context_data
        self.assertIn("is_staff", context_data)
        self.assertEqual(context_data["is_staff"]["selected"], 1)
        self.assertIn("choices", context_data["is_staff"])


class LoginPageTestCase(TestCase):
    url = reverse_lazy("account_login")

    def test_login_page_integrate(self):
        resp = self.client.get(self.url)
        self.assertContains(resp, "<form ")
        self.assertContains(resp, "login")
        self.assertContains(resp, "password")


class TranslatedUserObjectPermissionsFormTestCase(TestCase):
    def setUp(self):
        self.obj = UserFactory()
        self.user = UserFactory()

    def test_delete_all_permissions(self):
        assign_perm("users.change_user", self.user, self.obj)
        self.assertTrue(self.user.has_perm("users.change_user", self.obj))
        form = TranslatedUserObjectPermissionsForm(
            data={"permissions": ""}, user=self.user, obj=self.obj
        )
        self.assertTrue(form.is_valid())
        form.save_obj_perms()
        self.assertFalse(self.user.has_perm("users.change_user", self.obj))
        self.assertEqual(get_perms(self.user, self.obj), [])


class TranslatedManageObjectPermissionFormTestCase(TestCase):
    def test_limit_choices_of_users(self):
        obj = UserFactory()
        managed_user = UserFactory()
        form = TranslatedManageObjectPermissionForm(
            data={"permissions": ["change_user"], "users": [managed_user.pk]},
            actor=managed_user,
            obj=obj,
        )
        self.assertTrue(form.is_valid())
        form = TranslatedManageObjectPermissionForm(
            data={"permissions": ["change_user"], "users": [UserFactory().pk]},
            actor=managed_user,
            obj=obj,
        )
        self.assertFalse(form.is_valid())


class UserProfileViewTestCase(TestCase):
    url = reverse("users:profile")
    login_page = reverse("account_login")

    def setUp(self):
        self.regular_user = UserFactory()
        self.staff_user = StaffFactory()

    def test_profile_page_not_visible_for_anonymous(self):
        response = self.client.get(self.url)
        self.assertIn(self.login_page, response.url)

    def test_profile_page_visible_for_authenticated(self):
        self.client.login(username=self.regular_user.username, password="pass")

        response = self.client.get(self.url)
        self.assertContains(response, self.regular_user.username)

    def test_event_reminder_setting_visible_for_staff_only(self):
        self.client.login(username=self.regular_user.username, password="pass")

        response = self.client.get(self.url)
        self.assertNotContains(response, "reminder")

        self.client.login(username=self.staff_user.username, password="pass")

        response = self.client.get(self.url)
        self.assertContains(response, "reminder")

    def test_store_user_profile(self):
        self.client.login(username=self.regular_user.username, password="pass")
        www = "http://example.com"
        description = "asd"

        response = self.client.post(self.url, {"www": www, "description": description})

        expected_redirect = reverse(
            "users:detail", kwargs={"username": self.regular_user.username}
        )
        self.assertRedirects(response, expected_redirect)

        self.assertEqual(self.regular_user.profile.www, www)
        self.assertEqual(self.regular_user.profile.description, description)


class UserAutocompleteViewTestCase(TestCase):
    def setUp(self):
        self.regular_user = UserFactory()
        self.staff_user = StaffFactory()
        self.factory = RequestFactory()

    def test_staff_user_with_permission_can_view_regular_user(self):
        request = self.factory.get(f"?q={self.regular_user.username}")
        request.user = self.staff_user
        assign_perm("users.can_view_other", self.staff_user)
        response = UserAutocomplete.as_view()(request=request).getvalue()
        response = response.decode("utf-8")
        results = re.findall(r'<div data-value="[^"]*">(.*?)</div>', response)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0], escape(str(self.regular_user)))

    def test_staff_user_with_permission_can_not_view_reqular_user(self):
        request = self.factory.get(f"?q={self.regular_user.username}")
        request.user = self.staff_user
        response = UserAutocomplete.as_view()(request=request)
        self.assertNotContains(response, self.regular_user)


class UserAdminTestCase(AdminTestCaseMixin, TestCase):
    user_factory_cls = UserFactory
    factory_cls = UserFactory
    model = User


class ObjectMixin:
    def setUp(self):
        self.user = self.object = UserFactory(username="john")


class UserDeassignViewTestCase(ObjectMixin, TestCase):
    def get_url(self):
        return reverse("users:deassign", kwargs={"username": self.object.username})

    def login_permitted(self):
        self.client.login(username="john", password="pass")
        assign_perm("cases.can_assign", self.user)

    def test_show_form_no_error(self):
        # Given
        self.login_permitted()
        # When & Then
        self.get_check_200(self.get_url())

    def test_perform_successfully_for_staff(self):
        # Given
        self.login_permitted()
        case = CaseFactory()
        assign_perm("cases.can_view", self.user, case)
        # When
        self.client.post(self.get_url())
        # Then
        self.assertNotIn("can_view", self.user.get_all_permissions(case))

    def test_keep_permission_for_client(self):
        self.login_permitted()
        # Given
        case = CaseFactory()
        assign_perm("cases.can_view", case.client, case)
        # When
        self.client.post(self.get_url())
        # Then
        self.assertIn("can_view", case.client.get_all_permissions(case))


class AccountActivationViewTestCase(TestCase):
    def setUp(self):
        cache.clear()  # rate-limit counters live in the cache, not the DB
        self.user = User.objects.register_by_email(
            email="unverified@example.com", notify=False
        )

    def get_url(self, user=None, token=None):
        user = user or self.user
        uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
        token = (
            token if token is not None else account_activation_token.make_token(user)
        )
        return reverse("users:activate", kwargs={"uidb64": uidb64, "token": token})

    def test_unverified_account_has_no_usable_password(self):
        self.assertFalse(self.user.has_usable_password())

    def test_valid_token_shows_form(self):
        resp = self.client.get(self.get_url())
        # name="new_password1" (SetPasswordForm's field), not just "<form" -
        # every page also carries the WCAG-mode switch form now.
        self.assertContains(resp, 'name="new_password1"')

    def test_invalid_token_rejected(self):
        resp = self.client.get(self.get_url(token="bogus-token"))
        self.assertNotContains(resp, 'name="new_password1"')

    def test_activation_sets_password_and_logs_in(self):
        resp = self.client.post(
            self.get_url(),
            data={
                "new_password1": "a-Very-Str0ng-Pass",
                "new_password2": "a-Very-Str0ng-Pass",
            },
        )
        self.assertRedirects(resp, reverse("cases:list"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.has_usable_password())
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)

    def test_activation_confirms_email_address(self):
        self.client.post(
            self.get_url(),
            data={
                "new_password1": "a-Very-Str0ng-Pass",
                "new_password2": "a-Very-Str0ng-Pass",
            },
        )
        email_address = EmailAddress.objects.get(user=self.user, email=self.user.email)
        self.assertTrue(email_address.verified)
        self.assertTrue(email_address.primary)

    def test_activation_does_not_clobber_existing_primary_email(self):
        other_address = EmailAddress.objects.create(
            user=self.user,
            email="already-primary@example.com",
            verified=True,
            primary=True,
        )
        self.client.post(
            self.get_url(),
            data={
                "new_password1": "a-Very-Str0ng-Pass",
                "new_password2": "a-Very-Str0ng-Pass",
            },
        )
        other_address.refresh_from_db()
        self.assertTrue(other_address.primary)
        new_address = EmailAddress.objects.get(user=self.user, email=self.user.email)
        self.assertTrue(new_address.verified)
        self.assertFalse(new_address.primary)

    def test_token_is_single_use(self):
        url = self.get_url()
        self.client.post(
            url,
            data={
                "new_password1": "a-Very-Str0ng-Pass",
                "new_password2": "a-Very-Str0ng-Pass",
            },
        )
        self.client.logout()
        resp = self.client.get(url)
        self.assertNotContains(resp, 'name="new_password1"')

    def test_link_does_not_sign_in_the_team(self):
        # The link would skip two-factor authentication. Links sent before the
        # account joined the team must stop working too.
        url = self.get_url()
        for role in ("is_staff", "is_superuser"):
            with self.subTest(role=role):
                User.objects.filter(pk=self.user.pk).update(
                    is_staff=False, is_superuser=False
                )
                self.assertContains(self.client.get(url), 'name="new_password1"')
                User.objects.filter(pk=self.user.pk).update(**{role: True})
                self.assertNotContains(self.client.get(url), 'name="new_password1"')
                resp = self.client.post(
                    url,
                    data={
                        "new_password1": "a-Very-Str0ng-Pass",
                        "new_password2": "a-Very-Str0ng-Pass",
                    },
                )
                self.assertContains(resp, "Nieprawidłowy link aktywacyjny")
                self.assertNotIn("_auth_user_id", self.client.session)
                self.user.refresh_from_db()
                self.assertFalse(self.user.has_usable_password())
                self.assertFalse(self.user.has_confirmed_mailbox)

    @override_settings(MFA_ENFORCE_ENABLED=True)
    @patch("turnstile.fields.TurnstileField.validate", return_value=True)
    def test_team_member_sets_password_with_reset_and_needs_mfa(self, _mock):
        staff = User.objects.register_by_email(
            email="staff@example.com", notify=False, is_staff=True
        )
        self.client.post(
            reverse("account_reset_password"),
            data={"email": staff.email, "turnstile": "valid"},
        )
        self.assertEqual(mail.outbox[-1].to, [staff.email])
        link = re.search(r"https?://[^/]+(/\S+)", mail.outbox[-1].body)[1]
        form_url = self.client.get(link, follow=True).request["PATH_INFO"]
        password = "a-Very-Str0ng-Pass"
        self.client.post(form_url, data={"password1": password, "password2": password})
        staff.refresh_from_db()
        self.assertTrue(staff.check_password(password))
        staff.confirm_mailbox()
        self.client.post(
            reverse("account_login"), data={"login": staff.email, "password": password}
        )
        self.assertEqual(int(self.client.session["_auth_user_id"]), staff.pk)
        self.assertRedirects(
            self.client.get(reverse("cases:list")),
            reverse("mfa_index"),
            fetch_redirect_response=False,
        )

    @override_settings(ACCOUNT_RATE_LIMITS={"account_activation": "2/m/ip"})
    def test_post_beyond_rate_limit_returns_429(self):
        url = self.get_url(token="bogus-token")
        data = {"new_password1": "x", "new_password2": "x"}
        self.client.post(url, data=data)
        self.client.post(url, data=data)
        resp = self.client.post(url, data=data)
        self.assertEqual(resp.status_code, 429)

    @override_settings(ACCOUNT_RATE_LIMITS={"account_activation": "1/m/ip"})
    def test_get_requests_are_not_rate_limited(self):
        for _ in range(5):
            resp = self.client.get(self.get_url())
        self.assertContains(resp, "<form")


class AccountActivationTokenGeneratorTestCase(TestCase):
    """Activation tokens use their own timeout (30 days), decoupled from
    Django's global PASSWORD_RESET_TIMEOUT (3-day default) - see
    poradnia/users/tokens.py for why."""

    def setUp(self):
        self.user = User.objects.register_by_email(
            email="unverified-token@example.com", notify=False
        )

    def test_token_survives_past_djangos_default_password_reset_timeout(self):
        token = account_activation_token.make_token(self.user)
        with patch.object(
            AccountActivationTokenGenerator,
            "_now",
            return_value=datetime.now() + timedelta(days=4),
        ):
            self.assertTrue(account_activation_token.check_token(self.user, token))

    def test_token_expires_after_its_own_timeout(self):
        token = account_activation_token.make_token(self.user)
        with patch.object(
            AccountActivationTokenGenerator,
            "_now",
            return_value=datetime.now() + timedelta(days=31),
        ):
            self.assertFalse(account_activation_token.check_token(self.user, token))


class AccountActivationResendViewTestCase(TestCase):
    turnstile_data = {"turnstile": "valid-turnstile-response"}

    def setUp(self):
        cache.clear()  # rate-limit counters live in the cache, not the DB
        self.user = User.objects.register_by_email(
            email="unverified-resend@example.com", notify=False
        )

    def get_url(self, user=None):
        user = user or self.user
        uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
        return reverse("users:activate-resend", kwargs={"uidb64": uidb64})

    @patch("turnstile.fields.TurnstileField.validate", return_value=True)
    def test_resend_sends_new_activation_email(self, _mock):
        resp = self.client.post(self.get_url(), data=self.turnstile_data)
        self.assertRedirects(resp, reverse("account_login"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.user.email, mail.outbox[0].to)

    @patch("turnstile.fields.TurnstileField.validate", return_value=True)
    def test_resend_works_for_password_without_confirmed_address(self, _mock):
        self.user.set_password("a-Very-Str0ng-Pass")
        self.user.save()
        self.client.post(self.get_url(), data=self.turnstile_data)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.user.email, mail.outbox[0].to)

    @patch("turnstile.fields.TurnstileField.validate", return_value=True)
    def test_resend_is_noop_for_already_activated_account(self, _mock):
        self.user.confirm_mailbox()
        resp = self.client.post(self.get_url(), data=self.turnstile_data)
        self.assertRedirects(resp, reverse("account_login"))
        self.assertEqual(len(mail.outbox), 0)

    @patch("turnstile.fields.TurnstileField.validate", return_value=True)
    def test_resend_is_noop_for_unknown_uid(self, _mock):
        bogus_uidb64 = urlsafe_base64_encode(force_bytes(999999))
        resp = self.client.post(
            reverse("users:activate-resend", kwargs={"uidb64": bogus_uidb64}),
            data=self.turnstile_data,
        )
        self.assertRedirects(resp, reverse("account_login"))
        self.assertEqual(len(mail.outbox), 0)

    @patch("turnstile.fields.TurnstileField.validate", return_value=True)
    def test_response_is_identical_whether_or_not_the_uid_is_real(self, _mock):
        # Same status code and redirect target either way, so the endpoint
        # can't be used to enumerate which accounts exist.
        bogus_uidb64 = urlsafe_base64_encode(force_bytes(999999))
        real_resp = self.client.post(self.get_url(), data=self.turnstile_data)
        bogus_resp = self.client.post(
            reverse("users:activate-resend", kwargs={"uidb64": bogus_uidb64}),
            data=self.turnstile_data,
        )
        self.assertEqual(real_resp.status_code, bogus_resp.status_code)
        self.assertEqual(real_resp.url, bogus_resp.url)

    @patch("turnstile.fields.TurnstileField.validate", return_value=True)
    def test_team_gets_no_link_and_the_same_message(self, _mock):
        def resend(user):
            resp = self.client.post(
                self.get_url(user), data=self.turnstile_data, follow=True
            )
            return [str(message) for message in resp.context["messages"]]

        expected = resend(self.user)
        self.assertEqual(len(expected), 1)
        self.assertEqual(len(mail.outbox), 1)
        for user in (StaffFactory(), UserFactory(is_superuser=True)):
            self.assertEqual(resend(user), expected)
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(ACCOUNT_RATE_LIMITS={"account_activation_resend": "2/m/ip"})
    @patch("turnstile.fields.TurnstileField.validate", return_value=True)
    def test_post_beyond_ip_rate_limit_returns_429(self, _mock):
        url = self.get_url()
        self.client.post(url, data=self.turnstile_data)
        self.client.post(url, data=self.turnstile_data)
        resp = self.client.post(url, data=self.turnstile_data)
        self.assertEqual(resp.status_code, 429)

    @override_settings(
        ACCOUNT_RATE_LIMITS={
            "account_activation_resend": "20/m/ip",
            "account_activation_resend_target": "1/h/key",
        }
    )
    @patch("turnstile.fields.TurnstileField.validate", return_value=True)
    def test_per_account_cap_stops_sending_without_changing_the_response(self, _mock):
        url = self.get_url()
        first = self.client.post(url, data=self.turnstile_data)
        second = self.client.post(url, data=self.turnstile_data)
        self.assertEqual(first.status_code, second.status_code)
        self.assertEqual(first.url, second.url)
        self.assertEqual(len(mail.outbox), 1)


class UserAdminResendActivationEmailActionTestCase(TestCase):
    def setUp(self):
        self.admin = StaffFactory(password="password", is_superuser=True)
        self.client.login(username=self.admin.username, password="password")
        self.unactivated = User.objects.register_by_email(
            email="stuck@example.com", notify=False
        )

    def post_action(self, users):
        return self.client.post(
            reverse("admin:users_user_changelist"),
            data={
                "action": "resend_activation_email",
                helpers.ACTION_CHECKBOX_NAME: [user.pk for user in users],
            },
            follow=True,
        )

    def test_sends_activation_email(self):
        self.post_action([self.unactivated])
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.unactivated.email, mail.outbox[0].to)

    def test_skips_the_team_and_says_so(self):
        resp = self.post_action(
            [self.unactivated, StaffFactory(), UserFactory(is_superuser=True)]
        )
        self.assertEqual([m.to for m in mail.outbox], [[self.unactivated.email]])
        self.assertContains(resp, "Pominięto konta zespołu: 2.")

    def test_password_does_not_count_as_confirmed(self):
        client = UserFactory()
        self.post_action([client])
        self.assertIn(client.email, mail.outbox[0].to)

    def test_does_not_confirm_the_email_address(self):
        # Staff clicking "resend" is not proof of mailbox ownership - only
        # the user completing AccountActivationView is, so this action must
        # not mark the address verified itself.
        self.post_action([self.unactivated])
        self.assertFalse(EmailAddress.objects.filter(user=self.unactivated).exists())

    def test_skips_already_activated_account(self):
        activated = UserFactory(email="active@example.com")
        activated.confirm_mailbox()
        self.post_action([activated])
        self.assertEqual(len(mail.outbox), 0)


class AllauthAccountPagesTestCase(TestCase):
    """Smoke-renders the project's overrides of allauth's account templates."""

    def setUp(self):
        cache.clear()  # allauth rate-limit counters live in the cache
        self.user = UserFactory()
        self.primary = EmailAddress.objects.create(
            user=self.user, email=self.user.email, verified=True, primary=True
        )

    def assertRendersTemplate(self, url, template_name):
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, template_name)
        return resp

    def test_logout_page(self):
        self.client.force_login(self.user)
        self.assertRendersTemplate(reverse("account_logout"), "account/logout.html")

    def test_password_change_page(self):
        self.client.force_login(self.user)
        self.assertRendersTemplate(
            reverse("account_change_password"), "account/password_change.html"
        )

    def test_password_set_page_for_user_without_password(self):
        self.user.set_unusable_password()
        self.user.save()
        self.client.force_login(self.user)
        self.assertRendersTemplate(
            reverse("account_set_password"), "account/password_set.html"
        )

    def test_email_management_page_lists_addresses(self):
        EmailAddress.objects.create(
            user=self.user, email="second@example.com", verified=False
        )
        self.client.force_login(self.user)
        resp = self.assertRendersTemplate(
            reverse("account_email"), "account/email.html"
        )
        self.assertContains(resp, self.user.email)
        self.assertContains(resp, "second@example.com")

    def test_signup_page(self):
        self.assertRendersTemplate(reverse("account_signup"), "account/signup.html")

    @patch(
        "allauth.account.adapter.DefaultAccountAdapter.is_open_for_signup",
        return_value=False,
    )
    def test_signup_closed_page(self, _mock):
        self.assertRendersTemplate(
            reverse("account_signup"), "account/signup_closed.html"
        )

    def test_verification_sent_page(self):
        self.assertRendersTemplate(
            reverse("account_email_verification_sent"),
            "account/verification_sent.html",
        )

    def test_login_with_unverified_email_shows_verification_sent(self):
        self.primary.verified = False
        self.primary.save()
        resp = self.client.post(
            reverse("account_login"),
            data={"login": self.user.username, "password": "pass"},
            follow=True,
        )
        self.assertTemplateUsed(resp, "account/verification_sent.html")
        self.assertEqual(len(mail.outbox), 1)

    def test_email_confirm_page_with_valid_key(self):
        unverified = EmailAddress.objects.create(
            user=self.user, email="confirm-me@example.com", verified=False
        )
        key = EmailConfirmationHMAC(unverified).key
        resp = self.assertRendersTemplate(
            reverse("account_confirm_email", args=[key]), "account/email_confirm.html"
        )
        self.assertContains(resp, "confirm-me@example.com")

    def test_email_confirm_page_with_invalid_key(self):
        self.assertRendersTemplate(
            reverse("account_confirm_email", args=["bogus-key"]),
            "account/email_confirm.html",
        )

    def test_reauthenticate_page(self):
        self.client.force_login(self.user)
        self.assertRendersTemplate(
            reverse("account_reauthenticate"), "account/base_reauthenticate.html"
        )


class AllauthPasswordResetFlowTestCase(TestCase):
    def setUp(self):
        cache.clear()  # allauth rate-limit counters live in the cache
        self.user = UserFactory()
        EmailAddress.objects.create(
            user=self.user, email=self.user.email, verified=True, primary=True
        )

    def request_reset(self, email):
        return self.client.post(
            reverse("account_reset_password"), data={"email": email}, follow=True
        )

    def test_reset_page(self):
        resp = self.client.get(reverse("account_reset_password"))
        self.assertTemplateUsed(resp, "account/password_reset.html")

    def test_known_address_gets_reset_link(self):
        resp = self.request_reset(self.user.email)
        self.assertTemplateUsed(resp, "account/password_reset_done.html")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.user.email, mail.outbox[0].to)

    def test_unknown_address_gets_unknown_account_email(self):
        resp = self.request_reset("nobody@example.com")
        # Same page as for a known address, so the form can't be used to
        # probe which addresses have accounts.
        self.assertTemplateUsed(resp, "account/password_reset_done.html")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("nobody@example.com", mail.outbox[0].to)

    def test_reset_link_sets_new_password(self):
        self.request_reset(self.user.email)
        reset_url = re.search(r"https?://[^/\s]+(/\S+/key/\S+/)", mail.outbox[0].body)[
            1
        ]

        resp = self.client.get(reset_url, follow=True)
        self.assertTemplateUsed(resp, "account/password_reset_from_key.html")
        self.assertContains(resp, 'name="password1"')

        resp = self.client.post(
            resp.redirect_chain[-1][0],
            data={"password1": "a-Very-Str0ng-Pass", "password2": "a-Very-Str0ng-Pass"},
            follow=True,
        )
        self.assertTemplateUsed(resp, "account/password_reset_from_key_done.html")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("a-Very-Str0ng-Pass"))

    def test_invalid_reset_link_shows_token_failure(self):
        resp = self.client.get(
            reverse(
                "account_reset_password_from_key",
                kwargs={"uidb36": "zz", "key": "bogus-key"},
            )
        )
        self.assertTemplateUsed(resp, "account/password_reset_from_key.html")
        self.assertNotContains(resp, 'name="password1"')


class AllauthMfaPagesTestCase(TestCase):
    def setUp(self):
        cache.clear()  # allauth rate-limit counters live in the cache
        self.user = StaffFactory()
        EmailAddress.objects.create(
            user=self.user, email=self.user.email, verified=True, primary=True
        )
        self.secret = generate_totp_secret()
        TOTP.activate(self.user, self.secret)
        RecoveryCodes.activate(self.user)

    def login_with_password(self):
        return self.client.post(
            reverse("account_login"),
            data={"login": self.user.username, "password": "pass"},
            follow=True,
        )

    def current_totp_code(self):
        counter = next(yield_hotp_counters_from_time())
        return format_hotp_value(hotp_value(self.secret, counter))

    def test_mfa_index_page(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("mfa_index"))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "mfa/index.html")

    def test_password_login_asks_for_totp_code(self):
        resp = self.login_with_password()
        self.assertTemplateUsed(resp, "mfa/base_entrance.html")
        self.assertContains(resp, 'name="code"')

    def login_with_password_and_totp(self):
        self.login_with_password()
        return self.client.post(
            reverse("mfa_authenticate"), data={"code": self.current_totp_code()}
        )

    def test_valid_totp_code_completes_login(self):
        resp = self.login_with_password_and_totp()
        self.assertRedirects(resp, reverse("home"), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)

    def test_recovery_codes_page_requires_reauthentication(self):
        # A real staff login: with only a password record (force_login, or a
        # bare reauthentication) EnforceStaffMfaOnPasswordLoginMiddleware
        # bounces every page to mfa_index instead.
        self.login_with_password_and_totp()
        resp = self.client.get(reverse("mfa_view_recovery_codes"))
        self.assertRedirects(
            resp,
            reverse("account_reauthenticate")
            + "?next="
            + quote(reverse("mfa_view_recovery_codes"), safe=""),
            fetch_redirect_response=False,
        )

        # Only an explicit reauthentication counts - a fresh login doesn't.
        self.client.post(reverse("account_reauthenticate"), data={"password": "pass"})
        resp = self.client.get(reverse("mfa_view_recovery_codes"))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "mfa/recovery_codes/index.html")
        self.assertTemplateUsed(resp, "mfa/base_manage.html")


class DeleteSpamUsersCommandTestCase(TestCase):
    def call(self, answer="y", **options):
        out = StringIO()
        with patch("builtins.input", return_value=answer) as mock_input:
            call_command("delete_spam_users", stdout=out, **options)
        return out.getvalue(), mock_input

    def make_spam(self, days_ago=100, **kwargs):
        user = UserFactory(**kwargs)
        User.objects.filter(pk=user.pk).update(
            date_joined=timezone.now() - timedelta(days=days_ago)
        )
        return user

    def assertExists(self, *users):
        for user in users:
            self.assertTrue(User.objects.filter(pk=user.pk).exists(), user)

    def assertDeleted(self, *users):
        for user in users:
            self.assertFalse(User.objects.filter(pk=user.pk).exists(), user)

    def test_limit_is_required(self):
        with self.assertRaises(CommandError):
            call_command("delete_spam_users")

    def test_limit_must_be_positive(self):
        with self.assertRaises(CommandError):
            call_command("delete_spam_users", limit=0)

    def test_deletes_oldest_spam_users_up_to_limit(self):
        oldest = self.make_spam(days_ago=130)
        older = self.make_spam(days_ago=120)
        newest = self.make_spam(days_ago=110)
        out, _ = self.call(limit=2)
        self.assertIn("Spam users matching the criteria: 3", out)
        self.assertIn("Users to be deleted (limit 2): 2", out)
        self.assertDeleted(oldest, older)
        self.assertExists(newest)

    def test_skips_non_spam_staff_and_advice_users(self):
        logged_in = self.make_spam(last_login=timezone.now())
        client = self.make_spam()
        CaseFactory(client=client)
        staff = self.make_spam(is_staff=True)
        superuser = self.make_spam(is_superuser=True)
        advice = AdviceFactory()
        anonymous = get_anonymous_user()
        # 0 disables the age filter, so only the spam criteria protect them
        out, mock_input = self.call(limit=100, older_than_days=0)
        self.assertIn("Users to be deleted (limit 100): 0", out)
        mock_input.assert_not_called()
        self.assertExists(
            logged_in,
            client,
            staff,
            superuser,
            advice.advicer,
            advice.created_by,
            anonymous,
        )

    def test_email_domain_filter(self):
        match = self.make_spam(email="spam@Spam.example")
        subdomain = self.make_spam(email="spam@mail.spam.example")
        other = self.make_spam(email="spam@other.example")
        self.call(limit=100, email_domain="@spam.EXAMPLE")
        self.assertDeleted(match)
        self.assertExists(subdomain, other)

    def test_older_than_days_defaults_to_90(self):
        old = self.make_spam(days_ago=91)
        recent = self.make_spam(days_ago=89)
        self.call(limit=100)
        self.assertDeleted(old)
        self.assertExists(recent)

    def test_older_than_days_filter(self):
        old = self.make_spam(days_ago=30)
        recent = self.make_spam(days_ago=1)
        self.call(limit=100, older_than_days=7)
        self.assertDeleted(old)
        self.assertExists(recent)

    def test_older_than_days_must_not_be_negative(self):
        with self.assertRaises(CommandError):
            call_command("delete_spam_users", limit=1, older_than_days=-1)

    def test_declined_confirmation_deletes_nothing(self):
        user = self.make_spam()
        out, _ = self.call(answer="n", limit=100)
        self.assertIn("Aborted, nothing deleted.", out)
        self.assertExists(user)


class MfaUnverifiedEmailTestCase(TestCase):
    def test_message_names_every_unverified_address(self):
        user = UserFactory()
        EmailAddress.objects.create(
            user=user, email=user.email, verified=True, primary=True
        )
        EmailAddress.objects.create(user=user, email="second@example.com")
        self.client.force_login(user)

        resp = self.client.get(reverse("mfa_activate_totp"), follow=True)

        self.assertRedirects(resp, reverse("mfa_index"))
        self.assertContains(
            resp,
            "Zanim włączysz logowanie dwuetapowe, potwierdź albo usuń wszystkie "
            "niepotwierdzone adresy e-mail na swoim koncie.",
        )


class UserDisplayTestCase(TestCase):
    def test_email_confirmation_page_shows_full_name(self):
        user = UserFactory(username="jan123", first_name="Jan", last_name="Nowak")
        address = EmailAddress.objects.create(user=user, email=user.email)
        key = EmailConfirmationHMAC(address).key

        resp = self.client.get(reverse("account_confirm_email", args=[key]))

        self.assertContains(resp, "użytkowniczki Jan Nowak.")


class HasConfirmedMailboxTestCase(TestCase):
    def setUp(self):
        self.user = UserFactory()

    def test_password_without_verified_address(self):
        EmailAddress.objects.create(user=self.user, email=self.user.email)
        self.assertTrue(self.user.has_usable_password())
        self.assertFalse(self.user.has_confirmed_mailbox)

    def test_verified_address_without_password(self):
        self.user.set_unusable_password()
        EmailAddress.objects.create(
            user=self.user, email=self.user.email.upper(), verified=True
        )
        self.assertTrue(self.user.has_confirmed_mailbox)

    def test_only_another_address_verified(self):
        EmailAddress.objects.create(
            user=self.user, email="other@example.com", verified=True
        )
        self.assertFalse(self.user.has_confirmed_mailbox)


class GoogleSignInConfirmsMailboxTestCase(TestCase):
    """Goes through allauth's own Google login flow, which connects an
    existing account by e-mail without saving the address."""

    def google_login(self, email, uid="1234567890"):
        request = RequestFactory().get("/")
        SessionMiddleware(lambda r: None).process_request(request)
        MessageMiddleware(lambda r: None).process_request(request)
        request.user = AnonymousUser()
        provider = get_social_adapter().get_provider(request, "google")
        sociallogin = provider.sociallogin_from_response(
            request,
            {"sub": uid, "email": email, "email_verified": True, "name": "Jan Nowak"},
        )
        with context.request_context(request):
            complete_login(request, sociallogin)

    def test_existing_account_connected_by_email(self):
        user = UserFactory()
        self.assertFalse(user.has_confirmed_mailbox)
        self.google_login(user.email.upper())
        user.refresh_from_db()
        self.assertTrue(SocialAccount.objects.filter(user=user).exists())
        self.assertTrue(user.has_confirmed_mailbox)
        self.assertTrue(user.emailaddress_set.get().primary)

    def test_already_connected_account_heals_on_next_login(self):
        user = UserFactory()
        user.set_unusable_password()
        user.save()
        SocialAccount.objects.create(
            user=user, provider="google", uid="1234567890", extra_data={}
        )
        self.google_login(user.email)
        self.assertTrue(user.has_confirmed_mailbox)


class ConfirmGoogleMailboxesMigrationTestCase(TestCase):
    def migrate(self):
        module = import_module(
            "poradnia.users.migrations.0032_confirm_mailbox_of_google_accounts"
        )
        module.confirm_google_mailboxes(apps, None)

    def google_account(self, user, email=None, verified=None):
        extra = {"email": email or user.email}
        if verified is not None:
            extra["email_verified"] = verified
        SocialAccount.objects.create(
            user=user, provider="google", uid=str(user.pk), extra_data=extra
        )

    def test_confirms_matching_address(self):
        user = UserFactory()
        self.google_account(user, email=user.email.upper(), verified=True)
        self.migrate()
        self.assertTrue(user.has_confirmed_mailbox)
        self.assertTrue(user.emailaddress_set.get().primary)

    def test_skips_other_address_or_unverified(self):
        other = UserFactory()
        self.google_account(other, email="someone-else@example.com")
        unverified = UserFactory()
        self.google_account(unverified, verified=False)
        self.migrate()
        self.assertFalse(other.has_confirmed_mailbox)
        self.assertFalse(unverified.has_confirmed_mailbox)

    def test_keeps_existing_primary(self):
        user = UserFactory()
        EmailAddress.objects.create(
            user=user, email="old@example.com", verified=True, primary=True
        )
        self.google_account(user)
        self.migrate()
        self.assertTrue(user.has_confirmed_mailbox)
        self.assertEqual(
            user.emailaddress_set.get(primary=True).email, "old@example.com"
        )
