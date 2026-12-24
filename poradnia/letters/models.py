import logging
from os.path import basename

import requests
from django.conf import settings
from django.contrib.admin.models import ADDITION, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.contrib.sites.shortcuts import get_current_site
from django.db import close_old_connections, models, transaction
from django.db.models import Count, F, Func, IntegerField
from django.forms.models import model_to_dict
from django.urls import reverse
from django.utils.html import format_html, mark_safe
from django.utils.translation import gettext_lazy as _
from model_utils import Choices
from model_utils.fields import MonitorField, StatusField

from poradnia.cases.models import Case
from poradnia.cases.utils import get_users_with_perm
from poradnia.records.models import AbstractRecord, AbstractRecordQuerySet
from poradnia.users.models import User
from poradnia.utils.constants import NAME_MAX_LENGTH
from poradnia.utils.mixins import FormattedDatetimeMixin, UserPrettyNameMixin

from .templatetags.format_text import format_text
from .utils import date_random_path, sanitize_html

logger = logging.getLogger(__name__)


class LetterQuerySet(
    FormattedDatetimeMixin, UserPrettyNameMixin, AbstractRecordQuerySet
):
    def for_user(self, user):
        qs = super().for_user(user)
        if not user.is_staff:
            qs = qs.filter(status=Letter.STATUS.done)
        return qs

    def last_staff_send(self):
        return (
            self.filter(status="done", created_by__is_staff=True)
            .order_by("-created_on", "-id")
            .all()[0]
        )

    def last_received(self):
        return (
            self.filter(created_by__is_staff=False)
            .order_by("-created_on", "-id")
            .all()[0]
        )

    def last(self):
        return self.order_by("-created_on", "-id").all()[0]

    def case(self, case):
        return self.filter(record__case=case)

    def count_by_case(self, cases):
        """Return {case pk: number of letters} using one query for all cases."""
        return dict(
            self.filter(case__in=[case.pk for case in cases])
            .order_by()
            .values_list("case")
            .annotate(Count("pk"))
        )

    def with_month_year(self):
        return self.annotate(
            month=Func(F("created_on"), function="month", output_field=IntegerField())
        ).annotate(
            year=Func(F("created_on"), function="year", output_field=IntegerField())
        )


class Letter(AbstractRecord):
    STATUS = Choices(("staff", _("Staff")), ("done", _("Done")))
    GENRE = Choices("mail", "comment", "app_message", "ai_message", "ai_message_staff")
    genre = models.CharField(choices=GENRE, default=GENRE.comment, max_length=20)
    status = StatusField(db_index=True)
    status_changed = MonitorField(monitor="status")
    accept = MonitorField(
        monitor="status", when=["done"], verbose_name=_("Accepted on")
    )
    name = models.CharField(
        max_length=(NAME_MAX_LENGTH + 50), verbose_name=_("Subject")
    )
    text = models.TextField(verbose_name=_("Text"))
    html = models.TextField(verbose_name=_("Mail formatted HTML"), blank=True)
    signature = models.TextField(verbose_name=_("Signature"), blank=True, null=True)
    created_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        related_name="letter_created_by",
        verbose_name=_("Created by"),
        on_delete=models.CASCADE,
    )
    created_by_is_staff = models.BooleanField(
        verbose_name="Created by staff member"
    )  # redundant to preserve status after member exit
    created_on = models.DateTimeField(auto_now_add=True, verbose_name=_("Created on"))
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Modified by"),
        null=True,
        on_delete=models.CASCADE,
        related_name="letter_modified_by",
    )
    modified_on = models.DateTimeField(
        auto_now=True, null=True, blank=True, verbose_name=_("Modified on")
    )
    eml = models.FileField(
        _("Raw message contents"),
        null=True,
        upload_to="messages",
        help_text=_("Original full content of message"),
    )

    objects = LetterQuerySet.as_manager()

    class Meta:
        verbose_name = _("Letter")
        verbose_name_plural = _("Letters")
        ordering = ["-created_on", "-pk"]
        indexes = [
            models.Index(fields=["created_on", "id"], name="letter_created_on_idx"),
            models.Index(
                fields=["created_by_is_staff", "created_on"],
                name="letter_staff_created_on_idx",
            ),
        ]

    def __str__(self):
        return self.name

    def get_users(self, force_all=False):
        users_to_notify = self.get_users_with_perms()

        if self.status == self.STATUS.staff or force_all:
            users_to_notify = users_to_notify.filter(is_staff=True)

        return users_to_notify

    def get_absolute_url(self):
        case_url = self.record.case_get_absolute_url()
        return f"{case_url}#letter-{self.pk}"

    def render_letter_link(self):
        url = self.get_absolute_url()
        label = self.name
        return format_html('<a href="{}">{}</a>', url, label)

    def render_admin_delete_link(self):
        url = reverse("admin:letters_letter_delete", args=(self.id,))
        label = _("Delete letter") + f" {self.id}"
        return mark_safe(
            f'<a href="{url}"><i class="fas fa-trash-can"></i> {label}</a>'
        )

    def is_done(self):
        return (
            True
            if self.status == self.STATUS.done
            or self.genre == self.GENRE.comment
            or self.genre == self.GENRE.ai_message
            or self.genre == self.GENRE.ai_message_staff
            else False
        )

    def get_ai_request(self):
        """The AI request (articles search or similar cases) behind this letter."""
        return getattr(self, "ai_search_request", None) or getattr(
            self, "ai_similar_cases_request", None
        )

    def get_ai_search_request(self):
        return self.get_ai_request()

    def is_html(self):
        return bool(self.html)

    def sanitized_html(self):
        # Sanitised on read as well as on write: rows saved before the forms
        # sanitised their input still hold raw client-supplied HTML.
        return mark_safe(sanitize_html(self.html))

    # TOD0 - fix; long lines are not wrapped properly
    def render_as_html(self):
        if self.is_html():
            return self.sanitized_html()
        else:
            return f"<pre>{format_text(self.text)}</pre>"

    def get_edit_url(self):
        return reverse("letters:edit", kwargs={"pk": self.pk})

    def get_send_url(self):
        return reverse("letters:send", kwargs={"pk": self.pk})

    def set_new_case(self):
        self.case = Case.objects.create(
            subject=self.name, created_by=self.created_by, client=self.client
        )

    def send_notification(self, *args, **kwargs):
        senders = get_users_with_perm(self.case, "can_send_to_client")
        management = User.objects.filter(notify_unassigned_letter=True).all()

        user_qs = self.get_users_with_perms()

        if self.status != Letter.STATUS.done:
            user_qs = User.objects.filter(is_staff=True).distinct() & user_qs

        if senders.count() == 0:
            user_qs = user_qs | management.distinct()

        kwargs["user_qs"] = user_qs

        return super().send_notification(*args, **kwargs)

    def save_attachments(self, files=[]):
        content_type = ContentType.objects.get_for_model(Attachment)
        for file in files:
            obj = Attachment.objects.create(attachment=file, letter=self)
            change_dict = model_to_dict(obj)
            LogEntry.objects.log_action(
                user_id=self.created_by.id,
                content_type_id=content_type.id,
                object_id=obj.id,
                object_repr=str(obj),
                action_flag=ADDITION,
                change_message=f"{change_dict}",
            )

    def update_attachments_text_content(self):
        """
        Synchronously update text_content for all attachments of this letter.

        Returns a structured summary dict.
        """
        # Materialise the PKs up front instead of looping over .iterator():
        # update_text_content() calls close_old_connections() after a slow
        # file-to-text request, and an open iterator cursor on the closed
        # connection then fails with MySQL error 2006.
        attachment_pks = list(self.attachment_set.values_list("pk", flat=True))
        attachments_total = len(attachment_pks)

        logger.info(
            "Letter %s - attachments to update text content: %s",
            self.pk,
            attachments_total,
        )

        updated = 0
        failed = 0
        updated_attachment_pks = []
        failed_attachment_pks = []

        for attachment_pk in attachment_pks:
            attachment = Attachment.objects.filter(pk=attachment_pk).first()
            if attachment is None:
                logger.info(
                    "Letter %s - attachment pk=%s deleted before text update.",
                    self.pk,
                    attachment_pk,
                )
                continue
            ok = attachment.update_text_content()
            if ok:
                updated += 1
                updated_attachment_pks.append(attachment.pk)
                logger.info(
                    "Letter %s - attachment pk=%s text content updated.",
                    self.pk,
                    attachment.pk,
                )
            else:
                failed += 1
                failed_attachment_pks.append(attachment.pk)
                logger.warning(
                    "Letter %s - attachment pk=%s text content update failed.",
                    self.pk,
                    attachment.pk,
                )

        result = {
            "letter_pk": self.pk,
            "status": "done",
            "attachments_total": attachments_total,
            "attachments_updated": updated,
            "attachments_failed": failed,
            "updated_attachment_pks": updated_attachment_pks,
            "failed_attachment_pks": failed_attachment_pks,
        }

        logger.info(
            "Letter %s - attachments text content update finished: %s",
            self.pk,
            result,
        )
        return result

    def enqueue_attachments_text_content_update(self):
        """
        Enqueue attachment text extraction after current DB transaction commits.
        """
        from poradnia.letters.tasks import update_letter_attachments_text_content_task

        transaction.on_commit(
            lambda: update_letter_attachments_text_content_task.delay(self.pk)
        )

    def enqueue_new_case_pipeline(self):
        """
        Enqueue the new-case pipeline (attachment text extraction, then AI tags
        and FOI article search, each gated by its AUTO_* setting) for the case
        this letter opened, after the current DB transaction commits.

        Call it only for the first letter of a newly created case, whatever
        channel created it (inbound e-mail, web form).
        """
        from poradnia.cases.tasks import process_new_case_pipeline_task

        case_pk, letter_pk = self.case_id, self.pk
        transaction.on_commit(
            lambda: process_new_case_pipeline_task.delay(case_pk, letter_pk)
        )


lrc_cup = "letter__record__case__caseuserobjectpermission"


class AttachmentQuerySet(models.QuerySet):
    def for_user(self, user):
        qs = self
        if not user.has_perm("cases.can_view_all"):
            content_type = ContentType.objects.get_for_model(Case)
            qs = qs.filter(
                **{
                    f"{lrc_cup}__permission__codename": "can_view",
                    f"{lrc_cup}__permission__content_type": content_type,
                    f"{lrc_cup}__user": user,
                }
            )
        if not user.is_staff:
            qs = qs.filter(letter__status=Letter.STATUS.done)
        return qs


class Attachment(models.Model):
    letter = models.ForeignKey(to=Letter, on_delete=models.CASCADE)
    attachment = models.FileField(
        upload_to=date_random_path,
        verbose_name=_("File"),
        max_length=500,
    )
    text_content = models.TextField(
        verbose_name=_("Text content"), blank=True, null=True
    )
    text_content_update_result = models.TextField(
        verbose_name=_("Text content update result"), blank=True, null=True
    )
    objects = AttachmentQuerySet.as_manager()

    class Meta:
        verbose_name = _("Attachment")
        verbose_name_plural = _("Attachments")
        ordering = ["id"]

    @property
    def filename(self):
        return basename(self.attachment.name)

    def __str__(self):
        return "%s" % (self.filename)

    def get_absolute_url(self):
        return reverse(
            "letters:attachment_download",
            kwargs={
                "letter_pk": self.letter_id,
                "case_pk": self.letter.case_id,
                "pk": self.pk,
            },
        )

    def get_full_url(self):
        return "".join(
            ["https://", get_current_site(None).domain, self.get_absolute_url()]
        )

    def update_text_content(self):
        close_old_connections()
        try:
            logger.info(
                "Updating text content for attachment pk=%s file=%s",
                self.pk,
                self.attachment.name,
            )

            self.attachment.open("rb")
            try:
                response = requests.post(
                    settings.FILE_TO_TEXT_URL,
                    files={
                        "file": (
                            self.attachment.name.split("/")[-1],
                            self.attachment.read(),
                        )
                    },
                    headers={"Authorization": f"JWT {settings.FILE_TO_TEXT_TOKEN}"},
                    timeout=settings.FILE_TO_TEXT_REQUEST_TIMEOUTS,
                )
            finally:
                self.attachment.close()

            close_old_connections()

            if response.status_code != 200:
                msg = (
                    f"File to text API response: {response.status_code}, "
                    f"content: {response.text}"
                )
                logger.error(msg)
                self.text_content_update_result = msg
                self.save(update_fields=["text_content_update_result"])
                return False

            payload = response.json()
            log_payload = payload.copy()
            log_payload.pop("text", None)

            logger.info(
                "File to text API response: %s, %s",
                response.status_code,
                log_payload,
            )

            self.text_content = payload.get("text")
            self.text_content_update_result = payload.get("message", "")
            self.save(update_fields=["text_content", "text_content_update_result"])
            return True

        except Exception as exc:
            logger.exception(
                "Attachment pk=%s text content update failed: %s",
                self.pk,
                exc,
            )
            try:
                close_old_connections()
                self.text_content_update_result = str(exc)
                self.save(update_fields=["text_content_update_result"])
            except Exception:
                logger.exception(
                    "Attachment pk=%s failed to persist failure status",
                    self.pk,
                )
            return False
        finally:
            close_old_connections()

    @property
    def text_content_warning(self):
        warning = """
            Uwaga: treść załączników została odczytana maszynowo, więc może
            zawierać błędy związane z nieprawidłowym odczytaniem znaków,
            a także błędną interpretacją układu tekstu na stronie.
        """
        return warning  # " ".join(warning.split())
