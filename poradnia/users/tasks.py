import logging

import requests
from celery import shared_task
from django.contrib.sessions.models import Session
from django.utils import timezone

from poradnia.users.models import User
from poradnia.users.newsletter import is_newsletter_enabled, subscribe

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    ignore_result=False,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def clear_expired_sessions(self) -> dict:
    deleted_count, _ = Session.objects.filter(expire_date__lt=timezone.now()).delete()
    logger.info("Cleared %d expired sessions", deleted_count)
    return {"deleted": deleted_count}


@shared_task(
    ignore_result=False,
    autoretry_for=(requests.RequestException,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=5,
)
def subscribe_to_newsletter(user_pk):
    user = User.objects.filter(
        pk=user_pk,
        newsletter_consent_on__isnull=False,
        newsletter_subscribed_on__isnull=True,
    ).first()
    if user is None or not is_newsletter_enabled():
        return
    subscribe(user.email)
    User.objects.filter(pk=user_pk).update(newsletter_subscribed_on=timezone.now())
