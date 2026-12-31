from django.db import migrations


def confirm_google_mailboxes(apps, schema_editor):
    """Verify user.email of accounts Google signed in to by e-mail.

    allauth connected those accounts without saving the address, so they
    had no verified EmailAddress and got no case e-mails. Only where the
    address Google reported, and did not mark unverified, equals user.email;
    allauth connects accounts only by addresses the provider has verified.
    """
    SocialAccount = apps.get_model("socialaccount", "SocialAccount")
    EmailAddress = apps.get_model("account", "EmailAddress")

    accounts = SocialAccount.objects.filter(provider="google").select_related("user")
    for account in accounts.iterator():
        user = account.user
        extra = account.extra_data or {}
        email = (user.email or "").lower()
        if not email or (extra.get("email") or "").lower() != email:
            continue
        if extra.get("email_verified") is False:
            continue
        addresses = EmailAddress.objects.filter(email__iexact=email)
        if addresses.filter(user=user, verified=True).exists():
            continue
        if addresses.exclude(user=user).filter(verified=True).exists():
            continue
        address = addresses.filter(user=user).first()
        if address is None:
            address = EmailAddress(user=user, email=email)
        address.verified = True
        if not EmailAddress.objects.filter(user=user, primary=True).exists():
            address.primary = True
        address.save()


class Migration(migrations.Migration):
    dependencies = [
        ("users", "0031_add_clear_expired_sessions_periodic_task"),
        ("account", "0009_emailaddress_unique_primary_email"),
        ("socialaccount", "0006_alter_socialaccount_extra_data"),
    ]

    operations = [
        migrations.RunPython(confirm_google_mailboxes, migrations.RunPython.noop),
    ]
