import requests
from django.conf import settings

API_URL = "https://api.getresponse.com/v3/contacts"


def is_newsletter_enabled():
    return bool(settings.GETRESPONSE_API_KEY and settings.GETRESPONSE_LIST_ID)


def subscribe(email):
    response = requests.post(
        API_URL,
        json={
            "email": email,
            "campaign": {"campaignId": settings.GETRESPONSE_LIST_ID},
        },
        headers={"X-Auth-Token": f"api-key {settings.GETRESPONSE_API_KEY}"},
        timeout=settings.GETRESPONSE_TIMEOUT,
    )
    # Conflict: the address is already on the list.
    if response.status_code != requests.codes.conflict:
        response.raise_for_status()
