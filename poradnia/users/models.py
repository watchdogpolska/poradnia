import logging
import re
from email.utils import formataddr

from allauth.account.models import EmailAddress
from allauth.core import ratelimit
from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models
from django.db.models import (
    Case,
    Count,
    Exists,
    F,
    Func,
    IntegerField,
    OuterRef,
    Q,
    When,
)
from django.db.models.query import QuerySet
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext_lazy as _
from guardian.mixins import GuardianUserMixin
from guardian.utils import get_anonymous_user
from model_utils.choices import Choices
from sorl.thumbnail import ImageField

from poradnia.cases.models import Case as CaseModel
from poradnia.template_mail.utils import TemplateKey, TemplateMailManager
from poradnia.users.tokens import account_activation_token

_("Username or e-mail")  # Hack to overwrite django translation
_("Login")


cup_co = "caseuserobjectpermission__content_object"


def spam_user_q():
    """Shared by the admin IsSpamUserFilter and the delete_spam_users command:
    never logged in, no cases (as client, creator or modifier), no letters.

    Team members, superusers, users referenced by advices (Advice FKs to User
    are on_delete=PROTECT) and the system accounts (django-guardian's
    AnonymousUser and the bots, which never log in) are never treated as spam.
    """
    system_usernames = [
        settings.ANONYMOUS_USER_NAME,
        settings.JUDGEMENT_BOT_USERNAME,
        settings.AI_ASSISTANT_USERNAME,
    ]
    return Q(
        is_staff=False,
        is_superuser=False,
        last_login__isnull=True,
        case_client__isnull=True,
        case_created__isnull=True,
        case_modified__isnull=True,
        letter_created_by__isnull=True,
        advice__isnull=True,
        advice_created_by__isnull=True,
        advice_modified_by__isnull=True,
    ) & ~Q(username__in=system_usernames)


logger = logging.getLogger(__name__)


# Remove bidi controls commonly introduced by copy/paste
_BIDI_RE = re.compile(r"[\u202A\u202B\u202C\u202D\u202E\u2066\u2067\u2068\u2069]")


def normalize_email(raw: str) -> str:
    if not raw:
        return raw
    s = raw.strip().lower()
    s = _BIDI_RE.sub("", s)
    return s


class UserQuerySet(QuerySet):
    def for_user(self, user):
        if user.has_perm("users.can_view_other"):
            return self
        if user.is_staff:
            client_qs = CaseModel.objects.for_user(user).all().values("client")
            return self.filter(Q(pk=user.pk) | Q(is_staff=True) | Q(pk__in=client_qs))
        return self.filter(Q(pk=user.pk) | Q(is_staff=True))

    def spam(self):
        return self.filter(spam_user_q())

    def with_case_count(self):
        return self.annotate(case_count=Count("case_client", distinct=True))

    def with_case_count_assigned(self):
        free = Count(
            Case(
                When(
                    **{
                        f"{cup_co}__status": CaseModel.STATUS.free,
                        "then": f"{cup_co}__pk",
                    }
                ),
                default=None,
                output_field=IntegerField(),
            ),
            distinct=True,
        )

        active = Count(
            Case(
                When(
                    **{
                        f"{cup_co}__status": CaseModel.STATUS.assigned,
                        "then": f"{cup_co}__pk",
                    }
                ),
                default=None,
                output_field=IntegerField(),
            ),
            distinct=True,
        )

        closed = Count(
            Case(
                When(
                    **{
                        f"{cup_co}__status": CaseModel.STATUS.closed,
                        "then": f"{cup_co}__pk",
                    }
                ),
                default=None,
                output_field=IntegerField(),
            ),
            distinct=True,
        )

        moderated = Count(
            Case(
                When(
                    **{
                        f"{cup_co}__status": CaseModel.STATUS.moderated,
                        "then": f"{cup_co}__pk",
                    }
                ),
                default=None,
                output_field=IntegerField(),
            ),
            distinct=True,
        )

        return self.annotate(
            case_assigned_sum=free + active + closed + moderated,
            case_assigned_free=free,
            case_assigned_active=active,
            case_assigned_closed=closed,
            case_assigned_moderated=moderated,
        )

    def registered(self):
        user = get_anonymous_user()
        return self.exclude(pk=user.pk)

    def with_month_year(self):
        return self.annotate(
            month=Func(F("created_on"), function="month", output_field=IntegerField())
        ).annotate(
            year=Func(F("created_on"), function="year", output_field=IntegerField())
        )

    def active(self):
        start = timezone.now().replace(day=1)
        return self.filter(letter_created_by__created_on__date__gte=start).annotate(
            active=Count("letter_created_by")
        )

    def by_email(self, email):
        return self.filter(
            Q(email=email) | Q(emailaddress__email=email, emailaddress__verified=True)
        )


class CustomUserManager(UserManager.from_queryset(UserQuerySet)):
    def get_by_email_or_create(self, email, notify=True):
        try:
            # TODO: Support allauth EmailAddress
            user = self.model.objects.by_email(email).order_by("pk")[0]
        except IndexError:
            user = self.register_by_email(email=email, notify=notify)
        return user

    def email_to_unique_username(self, email, limit=8):
        suffix_len = len(str(limit)) + 1
        max_length = User._meta.get_field("username").max_length - suffix_len
        limit_org = limit
        prefix = re.sub(r"[^A-Za-z-]", "_", email)
        prefix = prefix[:max_length]
        if not User.objects.filter(username=prefix).exists():
            return prefix
        while limit > 0:
            username = f"{prefix}-{limit_org - limit + 1}"
            if not User.objects.filter(username=username).exists():
                return username
            limit -= 1
        raise ValueError(
            "This email are completely creepy. Unable to generate username"
        )

    def register_by_email(self, email, notify=True, **extra_fields):
        email = self.normalize_email(email)
        username = self.email_to_unique_username(email)
        # password=None leaves the account with an unusable password: nobody
        # has proven they own this mailbox yet, so no credential is created
        # or e-mailed until they follow the activation link and set one.
        user = self.create_user(username, email, password=None, **extra_fields)
        if notify:
            self.send_activation_email(user, existing_account=False)
        # Lets callers that still hold this instance skip a second link.
        user.activation_email_sent = notify
        return user

    def send_activation_email(self, user, existing_account=True):
        activation_path = user.get_activation_path()
        TemplateMailManager.send(
            TemplateKey.USER_ACTIVATION,
            recipient_list=[user.email],
            context={
                "user": user,
                "activation_path": activation_path,
                "existing_account": existing_account,
            },
        )

    def send_case_activation_email(self, request, user):
        """Send an activation link in place of the case registered e-mail.

        For a client whose address is unverified, so the case content is
        withheld (see User.has_confirmed_mailbox). An account that
        register_by_email() has just created already got a link. Limited per
        account so a client opening many cases is not flooded.

        Returns False if no link was sent: the limit held it back or the
        account belongs to the team (see User.can_activate_by_link).
        """
        if not user.can_activate_by_link:
            return False
        if getattr(user, "activation_email_sent", False):
            return True
        if not ratelimit.consume(
            request, action="case_activation_email", key=str(user.pk)
        ):
            return False
        self.send_activation_email(user)
        return True

    def with_verified_email(self):
        subquery = EmailAddress.objects.filter(user=OuterRef("pk"), verified=True)
        return self.annotate(has_verified_email=Exists(subquery)).filter(
            has_verified_email=True
        )

    def without_verified_email(self):
        subquery = EmailAddress.objects.filter(user=OuterRef("pk"), verified=True)
        return self.annotate(has_unverified_email=~Exists(subquery)).filter(
            has_unverified_email=True
        )


class User(GuardianUserMixin, AbstractUser):
    email = models.EmailField(unique=True)
    picture = ImageField(
        upload_to="avatars", verbose_name=_("Avatar"), null=True, blank=True
    )
    codename = models.CharField(
        max_length=15, null=True, blank=True, verbose_name=_("Codename")
    )
    nicename = models.CharField(
        max_length=300, null=True, blank=True, verbose_name=_("Nice Name")
    )
    is_content_editor = models.BooleanField(
        default=False,
        verbose_name=_("Content Editor"),
        help_text=_("Whether or not to show user tinycontent editable fields"),
    )
    notify_new_case = models.BooleanField(
        default=False,
        verbose_name=_("Notify about new case"),
        help_text=_("Whether or not to notify user about all new cases"),
    )
    notify_unassigned_letter = models.BooleanField(
        default=False,
        verbose_name=_("Defaults to reply in cases"),
        help_text=_(
            "Whether or not to notify user about any letter "
            + "in case without anybody who can reply to client"
        ),
    )
    notify_old_cases = models.BooleanField(
        default=False,
        verbose_name=_("Notify about old cases"),
        help_text=_("Whether or not to notify user about old cases"),
    )
    created_on = models.DateTimeField(
        auto_now_add=True, null=True, blank=True, verbose_name=_("Created on")
    )
    must_change_password = models.BooleanField(
        default=False, verbose_name=_("Must change password")
    )
    objects = CustomUserManager()

    def save(self, *args, **kwargs):
        self.nicename = self.get_nicename()
        self.email = normalize_email(self.email)
        super().save(*args, **kwargs)

    def get_codename(self):
        return self.codename or self.get_nicename()

    def get_nicename(self):
        if self.first_name or self.last_name:
            return self.get_full_name()
        return self.username

    def __str__(self):
        text = self.get_nicename()
        if self.is_staff:
            text += " (team)"
        return text

    def send_template_email(self, template_key, context=None, from_email=None, **kwds):
        return TemplateMailManager.send(
            template_key=template_key,
            recipient_list=[self.email],
            context=context or {},
            from_email=from_email,
            **kwds,
        )

    def _get_email_name(self, actor, from_email):
        if from_email:
            return formataddr((str(actor), from_email))
        return None

    def notify(self, actor, verb, **kwargs):
        if "target" not in kwargs:
            return

        template_key = TemplateKey.get_by_target_verb(kwargs["target"], verb)
        from_email = kwargs.get("from_email", None)

        email_name = self._get_email_name(actor, from_email)

        context = kwargs
        context["email"] = from_email  # TODO: Drop this alias
        context["actor"] = actor
        context["user"] = self
        logger.info(
            f"Sending notification email {template_key} "
            f"from {email_name} to {self.email} with context: {context}"
        )
        return self.send_template_email(template_key, context, email_name)

    def get_absolute_url(self):
        return reverse("users:detail", kwargs={"username": self.username})

    def get_activation_path(self):
        uid = urlsafe_base64_encode(force_bytes(self.pk))
        token = account_activation_token.make_token(self)
        return reverse("users:activate", kwargs={"uidb64": uid, "token": token})

    @property
    def has_confirmed_mailbox(self):
        """Whether case content may be e-mailed to self.email.

        Clients without it get an activation link (needs_activation_link).
        Only a verified address counts: account activation and allauth's
        confirmation link verify it, and Google sign-in arrives verified. A
        password alone does not: allauth's signup form sets one before the
        address is confirmed.
        """
        return self.emailaddress_set.filter(
            email__iexact=self.email, verified=True
        ).exists()

    @property
    def can_activate_by_link(self):
        """Whether an activation link may set the password and sign in.

        Never for the team. The link does not record a password login, so
        EnforceStaffMfaOnPasswordLoginMiddleware would not ask for the second
        factor. Team members set a password with allauth's password reset.
        """
        return not (self.is_staff or self.is_superuser)

    @property
    def needs_activation_link(self):
        return self.can_activate_by_link and not self.has_confirmed_mailbox

    def confirm_mailbox(self):
        """Mark self.email as verified and primary once ownership is proven."""
        email_address, _created = EmailAddress.objects.get_or_create(
            user=self, email=self.email
        )
        email_address.set_verified()
        email_address.set_as_primary(conditional=True)

    @property
    def has_verified_email(self):
        """Whether any address is verified, not necessarily self.email; see
        has_confirmed_mailbox before e-mailing case content."""
        return self.emailaddress_set.filter(verified=True).exists()

    class Meta:
        ordering = ["pk"]
        permissions = (("can_view_other", "Can view other"),)
        verbose_name = _("User")
        verbose_name_plural = _("Users")


class Profile(models.Model):
    EVENT_REMINDER_CHOICE = Choices(
        (0, "no_reminder", _("No reminder")),
        (1, "one_day", _("1 day")),
        (3, "three_days", _("3 days")),
        (7, "seven_days", _("7 days")),
    )
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)
    description = models.TextField(blank=True, verbose_name=_("Description"))
    www = models.URLField(null=True, blank=True, verbose_name=_("Homepage"))
    email_footer = models.TextField(
        null=True, blank=True, verbose_name=_("Email footer")
    )
    event_reminder_time = models.IntegerField(
        choices=EVENT_REMINDER_CHOICE,
        default=EVENT_REMINDER_CHOICE.one_day,
        verbose_name=_("Event Reminder Time"),
    )

    class Meta:
        verbose_name = _("Profile")
        verbose_name_plural = _("Profiles")
