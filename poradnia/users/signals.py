import logging

from allauth.account.signals import password_changed, password_set
from allauth.socialaccount.signals import social_account_added, social_account_updated
from django.dispatch import receiver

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


@receiver(social_account_added)
@receiver(social_account_updated)
def confirm_mailbox_from_provider(sender, request, sociallogin, **kwargs):
    # When Google signs in to an existing account by e-mail, allauth connects
    # it without saving the address (SocialLogin.save(connect=True)), so the
    # account kept no verified EmailAddress and got no case e-mails. Logins of
    # already connected accounts (social_account_updated) heal those too.
    user = sociallogin.user
    if user.has_confirmed_mailbox:
        return
    if any(
        address.verified and address.email.lower() == user.email.lower()
        for address in sociallogin.email_addresses
    ):
        user.confirm_mailbox()
        logger.info("Confirmed mailbox of user %s from social login", user.pk)
