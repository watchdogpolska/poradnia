from allauth.mfa.adapter import DefaultMFAAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext_lazy as _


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
