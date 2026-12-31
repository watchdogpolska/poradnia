import logging

from allauth.account.signals import (
    email_confirmed,
    password_changed,
    password_set,
    user_signed_up,
)
from django.db import transaction
from django.dispatch import receiver

from poradnia.users.tasks import subscribe_to_newsletter

logger = logging.getLogger(__name__)


@receiver(password_changed)
def clear_flag_on_password_changed(sender, request, user, **kwargs):
    user.must_change_password = False
    user.save(update_fields=["must_change_password"])
    logger.info("Cleared must_change_password flag for user %s", user.username)


@receiver(password_set)
def clear_flag_on_password_set(sender, request, user, **kwargs):
    user.must_change_password = False
    user.save(update_fields=["must_change_password"])
    logger.info("Cleared must_change_password flag for user %s", user.username)


# Only a confirmed address goes to the newsletter, or anyone could sign up
# somebody else's. An address from Google is confirmed already at sign-up.
def order_newsletter(user):
    if user.newsletter_consent_on and not user.newsletter_subscribed_on:
        # robust: a problem with the queue must not break the sign-up.
        transaction.on_commit(
            lambda: subscribe_to_newsletter.delay(user.pk), robust=True
        )


@receiver(email_confirmed)
def order_newsletter_on_email_confirmed(sender, request, email_address, **kwargs):
    if email_address.email.lower() == email_address.user.email.lower():
        order_newsletter(email_address.user)


@receiver(user_signed_up)
def order_newsletter_on_signup(sender, request, user, **kwargs):
    if user.has_verified_email:
        order_newsletter(user)
