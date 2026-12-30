from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.models import EmailAddress
from allauth.mfa.adapter import DefaultMFAAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class AccountAdapter(DefaultAccountAdapter):
    def can_delete_email(self, email_address):
        if not getattr(self.request, "mobile_account_page", False):
            return super().can_delete_email(email_address)
        # Poradnia requires an address even when the user can log in by username.
        has_other_address = (
            EmailAddress.objects.filter(user_id=email_address.user_id)
            .exclude(pk=email_address.pk)
            .exists()
        )
        return has_other_address and super().can_delete_email(email_address)

    def add_message(self, request, level, message_template=None, *args, **kwargs):
        match = request.resolver_match if request else None
        # Google sign-in returns through allauth's own URLs, which keep the
        # mobile layout in the session rather than in the URL.
        mobile = (match and match.namespace == "mobile") or (
            request and request.session.get("mobile_account_layout")
        )
        if mobile and message_template == "account/messages/logged_in.txt":
            return
        return super().add_message(request, level, message_template, *args, **kwargs)

    def get_password_change_redirect_url(self, request):
        # The mobile profile links here, so go back there instead of to the form.
        if getattr(request, "mobile_account_page", False):
            return reverse("mobile:profile")
        return super().get_password_change_redirect_url(request)

    def get_email_confirmation_url(self, request, emailconfirmation):
        match = request.resolver_match if request else None
        if match and match.view_name == "mobile:signup":
            path = reverse(
                "mobile:confirm_email", kwargs={"key": emailconfirmation.key}
            )
            return request.build_absolute_uri(path)
        return super().get_email_confirmation_url(request, emailconfirmation)

    def get_email_verification_redirect_url(self, email_address):
        match = self.request.resolver_match if self.request else None
        if match and match.view_name == "mobile:confirm_email":
            return reverse(
                "mobile:cases"
                if self.request.user.is_authenticated
                else "mobile:account_login"
            )
        return super().get_email_verification_redirect_url(email_address)

    def get_reset_password_from_key_url(self, key):
        match = self.request.resolver_match if self.request else None
        if match and (
            match.view_name == "mobile:account_reset_password"
            or (
                match.view_name == "account_reset_password"
                and getattr(self.request, "mobile_account_page", False)
            )
        ):
            uid, _, token = key.partition("-")
            return self.request.build_absolute_uri(
                reverse(
                    "mobile:account_reset_password_from_key",
                    kwargs={"uidb36": uid, "key": token},
                )
            )
        return super().get_reset_password_from_key_url(key)


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    def pre_social_login(self, request, sociallogin):
        # Only enforce for providers that supply verification status.
        extra = sociallogin.account.extra_data or {}
        email = extra.get("email")
        email_verified = extra.get("email_verified")

        # If provider didn't assert verification, don't auto-link based on email.
        if email and email_verified is False:
            raise PermissionDenied("Email not verified by provider.")


class MFAAdapter(DefaultMFAAdapter):
    error_messages = {
        **DefaultMFAAdapter.error_messages,
        # allauth refuses while any address is unverified, not only the primary
        # one, so a user with one verified address did not know what to fix.
        "unverified_email": _(
            "Before you turn on two-factor authentication, verify or remove every "
            "unverified email address on your account."
        ),
    }
