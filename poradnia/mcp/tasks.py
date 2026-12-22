from celery import shared_task
from django.core.management import call_command

from poradnia.mcp.files import delete_old_uploads


@shared_task
def clear_expired_tokens_task():
    call_command("oidc_cleartokens")


@shared_task
def delete_old_uploads_task():
    delete_old_uploads()
