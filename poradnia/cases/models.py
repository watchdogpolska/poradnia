import itertools
import logging
import re

import requests
from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import (
    ImproperlyConfigured,
    ObjectDoesNotExist,
    PermissionDenied,
)
from django.db import models
from django.db.models import (
    BooleanField,
    CharField,
    Count,
    Exists,
    F,
    Func,
    IntegerField,
    OuterRef,
    Prefetch,
    Q,
    expressions,
)
from django.db.models.functions import Cast
from django.db.models.query import QuerySet
from django.template import Context, Template
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from guardian.models import GroupObjectPermissionBase, UserObjectPermissionBase
from guardian.shortcuts import assign_perm, get_objects_for_user, get_users_with_perms
from model_utils import Choices, FieldTracker
from model_utils.fields import MonitorField, StatusField

from poradnia.utils.constants import NAME_MAX_LENGTH
from poradnia.utils.mixins import FormattedDatetimeMixin, UserPrettyNameMixin
from poradnia.utils.ui_mode import UI_MODE_WCAG, get_ui_mode
from poradnia.utils.utils import get_numeric_param

logger = logging.getLogger(__name__)


def delete_files_for_cases(cases):
    from poradnia.letters.models import Attachment, Letter

    # save=False: the rows are about to be deleted with the case, so saving
    # them is wasted work, and it breaks when another request has already
    # deleted them (the UPDATE matches no row, Django falls back to an INSERT
    # and the letter FK fails).
    def delete_qs(qs, field):
        for x in qs:
            if not getattr(x, field):
                continue
            getattr(x, field).delete(save=False)

    delete_qs(Attachment.objects.filter(letter__case__in=cases), "attachment")
    delete_qs(Letter.objects.filter(case__in=cases), "eml")


_HORIZONTAL_WHITESPACE_RE = re.compile(r"[ \t]+")
_TRAILING_WHITESPACE_RE = re.compile(r"[ \t]+\n")
_EXCESS_BLANK_LINES_RE = re.compile(r"\n{4,}")


def _normalize_whitespace(text):
    """Collapse runs of spaces/tabs and keep at most 2 blank lines in a row."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _HORIZONTAL_WHITESPACE_RE.sub(" ", text)
    text = _TRAILING_WHITESPACE_RE.sub("\n", text)
    text = _EXCESS_BLANK_LINES_RE.sub("\n\n\n", text)
    return text.strip()


def _resolve_advice_tag(advice, name, model):
    """
    Return (object, source) for an Advice tag: the staff-set FK first
    (source "advice"), else the AI suggestion's id in ai_assistant_tags
    (source "ai_tags"), looked up as an existing ``model`` row.
    """
    if advice is None:
        return None, ""
    obj = getattr(advice, name)
    if obj is not None:
        return obj, "advice"
    pk = (advice.ai_assistant_tags or {}).get(name)
    if isinstance(pk, int) and not isinstance(pk, bool):
        obj = model.objects.filter(pk=pk).first()
        if obj is not None:
            return obj, "ai_tags"
    return None, ""


class CaseQuerySet(FormattedDatetimeMixin, UserPrettyNameMixin, QuerySet):
    def for_assign(self, user):
        return self.filter(
            caseuserobjectpermission__user=user,
            caseuserobjectpermission__permission__codename="can_view",
        )

    def for_user(self, user):
        return get_objects_for_user(user, "can_view", self)

    def with_perm(self):
        return self.prefetch_related("caseuserobjectpermission_set")

    def with_record_count(self):
        return self.annotate(record_count=Count("record"))

    def with_involved_staff(self):
        qs = (
            CaseUserObjectPermission.objects.filter(user__is_staff=True)
            .select_related("permission", "user")
            .all()
        )
        return self.prefetch_related(
            Prefetch("caseuserobjectpermission_set", queryset=qs)
        )

    def involved_staff(self):
        involved_staff_ids = set(
            CaseUserObjectPermission.objects.filter(user__is_staff=True)
            .select_related("permission", "user")
            .values_list("user", flat=True)
            .all()
        )
        qs = (
            get_user_model()
            .objects.filter(id__in=involved_staff_ids)
            .order_by("nicename")
        )
        return qs

    def by_involved_in(self, user, by_user=True, by_group=False):
        condition = Q()
        if by_user:
            condition = condition | Q(caseuserobjectpermission__user=user)
        if by_group:
            condition = condition | Q(casegroupobjectpermission__group__user=user)
        return self.filter(condition)

    def by_msg(self, message):
        envelope = message.get_email_object().get(
            "Envelope-To"
        ) or message.get_email_object().get("To")
        if not envelope:
            return self.none()

        result = re.search(settings.PORADNIA_EMAIL_INPUT, envelope)

        if not result:
            return self.none()
        return self.filter(pk=result.group("pk"))

    def by_addresses(self, addresses):
        pks = [
            match.group("pk")
            for address in addresses
            if (match := re.match(settings.PORADNIA_EMAIL_INPUT, address))
        ]
        return self.filter(pk__in=pks)

    def order_for_user(self, user, is_next):
        order = "" if is_next else "-"
        if user.is_staff:
            field_name = self.model.STAFF_ORDER_DEFAULT_FIELD
        else:
            field_name = self.model.USER_ORDER_DEFAULT_FIELD
        return self.order_by(f"{order}{field_name}", "{}{}".format(order, "pk"))

    def with_month_year(self):
        return self.annotate(
            month=Func(F("created_on"), function="month", output_field=IntegerField())
        ).annotate(
            year=Func(F("created_on"), function="year", output_field=IntegerField())
        )

    def with_advice_status(self):
        return self.annotate(advice_count=Count("advice")).annotate(
            has_advice=expressions.Case(
                expressions.When(advice_count=0, then=False),
                default=True,
                output_field=BooleanField(),
            )
        )

    def with_ai_review_flags(self):
        from poradnia.advicer.models import Advice
        from poradnia.ai_assistant.models import (
            N8nArticlesSearchRequest,
            N8nSimilarCasesRequest,
        )

        return self.annotate(
            has_ai_articles=Exists(
                N8nArticlesSearchRequest.objects.filter(
                    case=OuterRef("pk"), letter__isnull=False
                )
            ),
            has_ai_articles_to_review=Exists(
                N8nArticlesSearchRequest.objects.filter(
                    case=OuterRef("pk"),
                    letter__isnull=False,
                    accepted_at__isnull=True,
                    rejected_at__isnull=True,
                )
            ),
            has_ai_similar_cases=Exists(
                N8nSimilarCasesRequest.objects.filter(
                    case=OuterRef("pk"), letter__isnull=False
                )
            ),
            has_ai_similar_cases_to_review=Exists(
                N8nSimilarCasesRequest.objects.filter(
                    case=OuterRef("pk"),
                    letter__isnull=False,
                    accepted_at__isnull=True,
                    rejected_at__isnull=True,
                )
            ),
            has_ai_tag_suggestion=Exists(
                Advice.objects.filter(
                    case=OuterRef("pk"), ai_tags_request__isnull=False
                )
            ),
        )

    def with_formatted_deadline(self):
        return self.annotate(
            # TODO add explicit datetime formatting with TZ for MySql
            deadline_str=Cast("deadline__time", output_field=CharField())
        )

    def area_filter(self, jst):
        return self.filter(
            advice__jst__tree_id=jst.tree_id,
            advice__jst__lft__range=(jst.lft, jst.rght),
        )

    def ajax_boolean_filter(self, request, prefix, field):
        filter_values = []
        for choice in [("yes", True), ("no", False)]:
            filter_name = prefix + choice[0]
            if get_numeric_param(request, filter_name):
                filter_values.append(choice[1])
        if filter_values:
            return self.filter(**{field + "__in": filter_values})
        else:
            return self.filter(**{field + "__isnull": True})

    def ajax_status_filter(self, request):
        choices = Case.STATUS._identifier_map
        filter_values = []
        for choice in choices.keys():
            filter_name = "status_" + choice.lower()
            if get_numeric_param(request, filter_name):
                filter_values.append(choices[choice])
        if filter_values:
            return self.filter(status__in=filter_values)
        else:
            return self.filter(status__isnull=True)

    def ajax_involved_staff_filter(self, request):
        involved_staff_filter = get_numeric_param(request, "involved_staff_filter")
        if involved_staff_filter:
            involved = get_user_model().objects.filter(id=involved_staff_filter).first()
            return self.by_involved_in(user=involved).distinct()
        return self

    def ajax_has_deadline_filter(self, request):
        # to provide empty queryset when none of the options is selected
        deadline_query = Q(deadline=0)
        # build query for deadline according to user selection
        for choice in [("yes", False), ("no", True)]:
            filter_name = "has_deadline_" + choice[0]
            if get_numeric_param(request, filter_name):
                deadline_query |= Q(deadline__isnull=choice[1])
        return self.filter(deadline_query)

    def ajax_has_tag_filter(self, request):
        # to provide empty queryset when none of the options is selected
        tag_query = Q(pk__in=[])
        # build query for tag according to user selection
        for choice in [("yes", False), ("no", True)]:
            filter_name = "has_tag_" + choice[0]
            if get_numeric_param(request, filter_name):
                tag_query |= Q(advice__isnull=choice[1])
        return self.filter(tag_query)

    def old_cases_to_delete(self):
        years_to_store = settings.YEARS_TO_STORE_CASES
        current_month = timezone.localtime().replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        oldest_date = current_month + relativedelta(years=-years_to_store)
        return self.filter(last_action__lt=oldest_date)

    def eligible_for_similar_cases(self):
        """Closed cases that belong in the similar-closed-cases index.

        The single source of truth for the index: used by the sync signals,
        the sync task, the sync command and the callback re-check. The sync
        task additionally requires SIMILAR_CASES_MIN_TEXT_CHARS of client
        text, which drops e.g. the emptied source case of a merge.
        """
        return self.filter(
            status=self.model.STATUS.closed,
            advice__isnull=False,
            advice__visible=True,
            advice__institution_kind__isnull=False,
            advice__institution_kind__is_undefined=False,
            advice__scope__isnull=False,
            advice__scope__is_out_of_scope=False,
        )


class Case(models.Model):
    STAFF_ORDER_DEFAULT_FIELD = "last_action"
    USER_ORDER_DEFAULT_FIELD = "last_send"
    STATUS = Choices(
        ("0", "free", _("free")),
        ("3", "moderated", _("moderated")),
        ("1", "assigned", _("assigned")),
        ("2", "closed", _("closed")),
    )
    STATUS_STYLE = {
        "0": "far fa-circle ",
        "1": "far fa-circle-dot",
        "3": "far fa-square-plus",
        "2": "fas fa-circle",
    }
    id = models.AutoField(verbose_name=_("Case number"), primary_key=True)
    name = models.CharField(max_length=NAME_MAX_LENGTH, verbose_name=_("Subject"))
    status = StatusField()
    status_changed = MonitorField(monitor="status")
    client = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        related_name="case_client",
        on_delete=models.CASCADE,
        verbose_name=_("Client"),
    )
    letter_count = models.IntegerField(default=0, verbose_name=_("Letter count"))
    last_send = models.DateTimeField(null=True, blank=True, verbose_name=_("Last send"))
    last_action = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Last action")
    )
    last_received = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Last received")
    )
    deadline = models.ForeignKey(
        to="events.Event",
        null=True,
        blank=True,
        related_name="event_deadline",
        on_delete=models.CASCADE,
        verbose_name=_("Dead-line"),
    )
    objects = CaseQuerySet.as_manager()
    tracker = FieldTracker(fields=["status"])
    created_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        related_name="case_created",
        verbose_name=_("Created by"),
        on_delete=models.CASCADE,
    )
    created_on = models.DateTimeField(auto_now_add=True, verbose_name=_("Created on"))
    modified_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.CASCADE,
        related_name="case_modified",
        verbose_name=_("Modified by"),
    )
    modified_on = models.DateTimeField(
        auto_now=True, null=True, blank=True, verbose_name=_("Modified on")
    )
    handled = models.BooleanField(default=False, verbose_name=_("Handled"))
    has_project = models.BooleanField(default=False, verbose_name=_("Has project"))
    advice_classification_response_status = models.IntegerField(
        null=True, blank=True, verbose_name=_("Advice classification response status")
    )
    advice_classification_request_sent_on = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Advice classification request sent on")
    )

    def status_display(self):
        return self.STATUS[self.status]

    def get_absolute_url(self):
        return reverse("cases:detail", kwargs={"pk": str(self.pk)})

    def render_case_link(self, user=None):
        url = self.get_absolute_url()
        # DataTables inserts this as HTML and the name is client-supplied.
        label = escape(self.name)
        bold_start = "" if self.handled else "<b>"
        bold_end = "" if self.handled else "</b>"
        link = f'{bold_start}<a href="{url}">{label}</a>{bold_end}'
        return link + self.render_advice_summary_button(user)

    def render_advice_summary_button(self, user):
        # Advice is staff-only data - same gate as case_detail.html's
        # "Advice tags" row.
        if not (user and user.is_staff and hasattr(self, "advice")):
            return ""
        return " " + render_to_string(
            "cases/_advice_summary_button.html", {"case": self}
        )

    def render_case_link_formatted(self, user):
        url = self.get_absolute_url()
        label = self.name
        template_string = """
            {% load cases_tags %}
            <span class="{{ object.status|status2css }}">
                {% if user.is_staff and not object.handled %}<b>{% endif %}
                <a href="{{ url }}">{{ label }}</a>
                {% if user.is_staff and not object.handled %}</b>{% endif %}
            </span>"""
        template = Template(template_string)
        context = Context({"object": self, "url": url, "label": label, "user": user})
        return template.render(context=context)

    def render_status(self):
        status_icon = self.STATUS_STYLE[self.status]
        if get_ui_mode() == UI_MODE_WCAG:
            return (
                f'<span class="{status_icon}" aria-hidden="true"></span>'
                f'<span class="visually-hidden">{self.get_status_display()}</span>'
            )
        return f'<span class="{status_icon}"></span>'

    def render_project_badge(self):
        if self.has_project:
            title = _("Reply to client to remove badge")
            name = _("Project")
            return f"""
                <span class="badge text-bg-success" title="{title}">
                <i class="fas fa-pencil"></i> {name}
                </span>
            """
        else:
            return ""

    def render_handled(self):
        if not self.handled:
            return '<span class="fas fa-check"></span>'
        else:
            return ""

    def render_involved_staff(self):
        # Sorting by user is required for itertools.groupby to group
        # correctly (it only groups contiguous runs of the same key). It is
        # done here, as order_by() would ignore the rows prefetched by
        # with_involved_staff() and run a query for every case. The
        # permission names are separately sorted() since their own order
        # otherwise depends on queryset/iteration order, which isn't stable
        # across process restarts - confirmed live, the same case's badge
        # tooltip rendered permissions in a different order after a plain
        # server restart with no data change at all.
        permissions = sorted(
            self.caseuserobjectpermission_set.all(), key=lambda p: p.user_id
        )
        grouped_permissions = itertools.groupby(permissions, lambda p: p.user)
        user_list = [
            {
                "grouper": key,
                "title": ", ".join(sorted(p.permission.name for p in group)),
            }
            for key, group in grouped_permissions
            if key.is_staff
        ]
        return "<br>".join([f"""
                <span class="badge text-bg-info" title="{escape(user["title"])}">
                {escape(user["grouper"].get_nicename())}</span>
            """ for user in user_list])

    def render_case_advice_link(self):
        try:
            return self.advice.render_advice_link()
        except ObjectDoesNotExist:
            return ""

    def get_edit_url(self):
        return reverse("cases:edit", kwargs={"pk": str(self.pk)})

    def get_close_url(self):
        return reverse("cases:close", kwargs={"pk": str(self.pk)})

    def get_users_with_perms(self, *args, **kwargs):
        return get_users_with_perms(self, with_group_users=False, *args, **kwargs)

    def __str__(self):
        return self.name

    def get_email(self):
        return settings.PORADNIA_EMAIL_OUTPUT % self.__dict__

    # TODO: Remove
    def perm_check(self, user, perm):
        if not (user.has_perm("cases." + perm) or user.has_perm("cases." + perm, self)):
            raise PermissionDenied
        return True

    class Meta:
        ordering = ["last_send"]
        indexes = [
            models.Index(fields=["last_action", "id"], name="case_last_action_idx"),
            models.Index(fields=["last_send", "id"], name="case_last_send_idx"),
            # The dashboard's year tabs filter cases by created_on__year.
            models.Index(fields=["created_on"], name="case_created_on_idx"),
        ]
        verbose_name = _("Case")
        verbose_name_plural = _("Cases")
        permissions = (
            ("can_view", _("Can view")),
            ("can_assign", _("Can assign new permissions")),
            ("can_send_to_client", _("Can send text to client")),
            ("can_manage_permission", _("Can assign permission")),
            ("can_add_record", _("Can add record")),
            ("can_change_own_record", _("Can change own records")),
            ("can_change_all_record", _("Can change all records")),
            ("can_change_case", _("Can change case")),
            ("can_close_case", _("Can close case")),
            ("can_merge_case", _("Can merge case")),
            # Global permission
            ("can_select_client", _("Can select client")),
        )

    def update_handled(self):
        from poradnia.letters.models import Letter

        try:
            obj = Letter.objects.case(self).filter(status="done").last()
            if obj.created_by.is_staff:
                self.handled = True
            else:
                self.handled = False
        except IndexError:
            self.handled = False
        self.save()

    def update_counters(self, save=True):
        from poradnia.letters.models import Letter

        letters_list = Letter.objects.case(self)
        self.letter_count = letters_list.count()
        try:
            last_action = letters_list.last()
            self.last_action = last_action.created_on
        except IndexError:
            pass

        try:
            last_send = letters_list.last_staff_send()
            self.last_send = last_send.status_changed or last_send.created_on
        except IndexError:
            self.last_send = None

        try:
            last_received = letters_list.last_received()
            self.last_received = last_received.created_on
        except IndexError:
            self.last_received = None

        try:
            self.deadline = (
                self.event_set.filter(deadline=True)
                .filter(time__gte=timezone.now())
                .order_by("time")
                .all()[0]
            )
        except IndexError:
            self.deadline = None

        if save:
            self.save()

    def update_status(self, reopen=False, save=True):
        if reopen or (self.status != self.STATUS.closed):
            if self.has_assignees():
                self.status = self.STATUS.assigned
            elif self.has_team():
                self.status = self.STATUS.moderated
            else:
                self.status = self.STATUS.free
        if save:
            self.save()

    def has_team(self):
        """
        Checks if there exists a staff member who has a permission to handle
        the case.
        """
        content_type = ContentType.objects.get_for_model(Case)
        qs = CaseUserObjectPermission.objects.filter(
            permission__content_type=content_type,
            content_object=self,
            user__is_staff=True,
        )
        return qs.exists()

    def has_assignees(self):
        """
        Checks if there exists a staff member who has a permission to handle
        the case.
        """
        content_type = ContentType.objects.get_for_model(Case)
        qs = CaseUserObjectPermission.objects.filter(
            permission__codename="can_send_to_client",
            permission__content_type=content_type,
            content_object=self,
            user__is_staff=True,
        )
        return qs.exists()

    def assign_perm(self):
        assign_perm("can_view", self.created_by, self)  # assign creator
        assign_perm("can_add_record", self.created_by, self)  # assign creator
        if self.created_by.has_perm("cases.can_send_to_client"):
            assign_perm("can_send_to_client", self.created_by, self)
        if self.created_by != self.client:
            assign_perm("can_view", self.client, self)  # assign client
            assign_perm("can_add_record", self.client, self)  # assign client

    def send_notification(self, actor, user_qs, target=None, **context):
        if target is None:
            target = self
        users_to_notify = user_qs
        User = get_user_model()
        if not settings.NOTIFY_AUTHOR:
            users_to_notify = User.objects.exclude(pk=actor.pk).distinct() & user_qs
        logger.info(
            f"Case: {self.id} - sending notification "
            f"to author: {settings.NOTIFY_AUTHOR}"
        )
        for user in users_to_notify:
            user.notify(
                actor=actor, target=target, from_email=self.get_email(), **context
            )
            logger.info(f"Notification sent to {user} with {context}")

    def close(self, actor, notify=True):
        self.modified_by = actor
        self.status = self.STATUS.closed
        if notify:
            self.send_notification(
                actor=actor, user_qs=self.get_users_with_perms(), verb="closed"
            )

    def reopen(self, actor):
        if self.status != self.STATUS.closed:
            return

        self.update_status(reopen=True, save=False)
        self.modified_by = actor
        self.save(
            update_fields=["status", "status_changed", "modified_by", "modified_on"]
        )

    def get_next_for_user(self, user, **kwargs):
        return self.get_next_or_prev_for_user(is_next=True, user=user)

    def get_prev_for_user(self, user, **kwargs):
        return self.get_next_or_prev_for_user(is_next=False, user=user)

    def get_next_or_prev_for_user(self, is_next, user, **kwargs):
        op = "gt" if is_next else "lt"
        if user.is_staff:
            field_name = self.STAFF_ORDER_DEFAULT_FIELD
        else:
            field_name = self.USER_ORDER_DEFAULT_FIELD
        param = getattr(self, field_name)
        q = Q()
        if param:
            q = q | Q(**{f"{field_name}__{op}": param})
        if self.pk:
            q = q | Q(**{field_name: param, "pk__%s" % op: self.pk})
        manager = self.__class__._default_manager.using(self._state.db).filter(**kwargs)
        qs = manager.filter(q)
        qs = qs.order_for_user(user=user, is_next=is_next)
        qs = qs.for_user(user)

        try:
            return qs[0]
        except IndexError:
            raise self.DoesNotExist(
                "%s matching query does not exist." % self.__class__._meta.object_name
            )

    def request_n8n_advice_classification(self):
        """
        Send this case to the configured n8n advice-classification webhook.

        The webhook is expected to create or update the Advice object related to
        this Case. The request is authenticated with a Bearer token and contains
        case context, the first two non-staff letters with attachment OCR text,
        active advicer taxonomy tags, client data, and the first involved staff
        user as advisor candidate.

        Required settings:
        - N8N_ADVICE_WEBHOOK_URL
        - N8N_ADVICE_WEBHOOK_TOKEN

        Returns the decoded JSON response when n8n returns JSON; otherwise
        returns a dict with the response status code and raw response text.
        Raises requests.HTTPError for non-2xx responses.
        """
        webhook_url = getattr(settings, "N8N_ADVICE_WEBHOOK_URL", None)
        webhook_token = getattr(settings, "N8N_ADVICE_WEBHOOK_TOKEN", None)

        if not webhook_url or not webhook_token:
            raise ImproperlyConfigured(
                "N8N_ADVICE_WEBHOOK_URL and N8N_ADVICE_WEBHOOK_TOKEN must be set."
            )

        response = requests.post(
            webhook_url,
            json=self._build_n8n_advice_payload(),
            headers={
                "Authorization": f"Bearer {webhook_token}",
                "Content-Type": "application/json",
            },
            timeout=getattr(settings, "N8N_ADVICE_WEBHOOK_TIMEOUT", 30),
        )
        response.raise_for_status()
        self.advice_classification_request_sent_on = timezone.now()
        self.advice_classification_response_status = response.status_code
        self.save(
            update_fields=[
                "advice_classification_request_sent_on",
                "advice_classification_response_status",
            ]
        )

        try:
            return response.json()
        except ValueError:
            return {
                "status_code": response.status_code,
                "text": response.text,
            }

    def _build_n8n_advice_payload(self):
        from poradnia.advicer.models import (
            Area,
            InstitutionKind,
            Issue,
            PersonKind,
        )
        from poradnia.letters.models import Letter

        def serialize_user(user):
            if not user:
                return None
            return {
                "id": user.pk,
                "name": (
                    user.get_nicename()
                    if hasattr(user, "get_nicename")
                    else user.get_full_name() or user.get_username()
                ),
            }

        def serialize_tags(model, *extra_fields):
            return list(
                model.objects.filter(active=True)
                .order_by("id")
                .values("id", "name", "tag_helper", *extra_fields)
            )

        letters = (
            Letter.objects.filter(
                record__case=self,
                created_by_is_staff=False,
            )
            .prefetch_related("attachment_set")
            .order_by("id")[:2]
        )

        advisor = (
            self.caseuserobjectpermission_set.filter(user__is_staff=True)
            .select_related("user")
            .order_by("user__nicename", "user_id")
            .first()
        )

        return {
            "case": {
                "id": self.pk,
                "name": self.name,
            },
            "letters": [
                {
                    "id": letter.pk,
                    "text": letter.text,
                    "attachments": [
                        {
                            "id": attachment.pk,
                            "text_content": attachment.text_content,
                        }
                        for attachment in letter.attachment_set.all().order_by("id")
                    ],
                }
                for letter in letters
            ],
            "issues": serialize_tags(
                Issue, "is_dip", "is_local_government", "is_slapp"
            ),
            "areas": serialize_tags(Area, "is_dip", "is_local_government", "is_slapp"),
            "person_kinds": serialize_tags(PersonKind, "is_undefined"),
            "institution_kinds": serialize_tags(InstitutionKind, "is_undefined"),
            "client": serialize_user(self.client),
            "advisor": serialize_user(advisor.user if advisor else None),
        }

    def get_client_messages_content(self):
        from poradnia.letters.models import Letter

        parts = []
        letters = (
            Letter.objects.filter(record__case=self, created_by_is_staff=False)
            .prefetch_related("attachment_set")
            .order_by("id")
        )
        for letter in letters:
            if letter.text:
                parts.append(letter.text)
            for attachment in letter.attachment_set.all().order_by("id"):
                if attachment.text_content:
                    parts.append(attachment.text_content)
        return "\n\n".join(parts)

    def get_similar_cases_text(self, max_chars=None):
        """
        Client text sent to the similar-closed-cases index and search.

        Unlike get_client_messages_content(), all client letter texts come
        first (in id order) and the attachments' text_content after them (in
        letter, then attachment order). The whole text is cut at max_chars, so
        the first letter is kept in full unless it alone exceeds the budget,
        later letters fill what is left, and attachments come last.
        """
        from poradnia.letters.models import Letter

        if max_chars is None:
            max_chars = settings.SIMILAR_CASES_TEXT_MAX_CHARS

        letters = (
            Letter.objects.filter(record__case=self, created_by_is_staff=False)
            .prefetch_related("attachment_set")
            .order_by("id")
        )
        letter_texts = []
        attachment_texts = []
        for letter in letters:
            letter_texts.append(letter.text)
            for attachment in sorted(letter.attachment_set.all(), key=lambda a: a.pk):
                attachment_texts.append(attachment.text_content)

        parts = [
            normalized
            for text in letter_texts + attachment_texts
            if (normalized := _normalize_whitespace(text))
        ]
        return "\n\n".join(parts)[:max_chars].strip()

    def find_similar_cases(self, requested_by):
        """
        Ask n8n for up to 3 similar closed cases. The result is delivered
        asynchronously via N8nSimilarCasesCallbackView as an ai_message_staff
        Letter on this case.

        Returns (ok, message_code). The pre-checks (institution kind, scope,
        client text) fail without creating an N8nSimilarCasesRequest row.
        """
        from poradnia.advicer.models import InstitutionKind, Scope
        from poradnia.ai_assistant.models import N8nSimilarCasesRequest

        advice = getattr(self, "advice", None)

        institution_kind, institution_kind_source = _resolve_advice_tag(
            advice, "institution_kind", InstitutionKind
        )
        if institution_kind is None or institution_kind.is_undefined:
            return False, "no_institution_kind"

        scope, scope_source = _resolve_advice_tag(advice, "scope", Scope)
        if scope is None:
            return False, "no_scope"
        if scope.is_out_of_scope:
            return False, "out_of_scope"

        text = self.get_similar_cases_text()
        if not text:
            return False, "no_client_text"

        obj = N8nSimilarCasesRequest(
            case=self,
            requested_by=requested_by,
            question=text,
            institution_kind=institution_kind,
            institution_kind_source=institution_kind_source,
            scope=scope,
            scope_source=scope_source,
        )
        ok = obj.send_request()
        return ok, "started" if ok else "request_failed"

    def search_articles_for_case(self, direct_search=False):
        """
        Send all client message content for this case to the n8n articles-search
        webhook and persist the request as an N8nArticlesSearchRequest.

        When direct_search=False (default), n8n classifies the question first:
        FOI-related questions proceed to article search; out-of-scope questions
        receive a redirect response without searching.

        When direct_search=True, classification is skipped and article search
        runs immediately. Use this when the caller has already established that
        the question is FOI-related (e.g. a staff-triggered action).

        The result is delivered asynchronously via the N8nArticlesSearchCallbackView
        and stored as a Letter with genre ai_message_staff on this case.
        """
        from poradnia.ai_assistant.models import N8nArticlesSearchRequest

        question = self.get_client_messages_content()
        obj = N8nArticlesSearchRequest(
            question=question,
            direct_search=direct_search,
            case=self,
        )
        return obj.search_articles()

    def request_ai_tags_for_case(self):
        """
        Send client messages content and active tag lists for this case to the
        n8n case-tags webhook and persist the request as an N8nCaseTagsRequest.

        The result is delivered asynchronously via the n8n callback.
        """
        from poradnia.ai_assistant.models import N8nCaseTagsRequest

        question = self.get_client_messages_content()
        obj = N8nCaseTagsRequest(
            question=question,
            case=self,
        )
        return obj.send_tags_request()


class DeleteCaseProxy(Case):
    class Meta:
        proxy = True
        verbose_name = _("Cases to delete")
        verbose_name_plural = _("Cases to delete")


class CaseUserObjectPermission(UserObjectPermissionBase):
    content_object = models.ForeignKey(Case, on_delete=models.CASCADE)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.permission.codename == "can_send_to_client":
            self.content_object.update_status()

    def delete(self, *args, **kwargs):
        """
        Note: this method is not invoked in usual circumstances (`remove_perm` call).
        """
        super().delete(*args, **kwargs)
        self.content_object.update_status()


class CaseGroupObjectPermission(GroupObjectPermissionBase):
    content_object = models.ForeignKey(Case, on_delete=models.CASCADE)


limit = {"content_type__app_label": "cases", "content_type__model": "case"}


class PermissionGroup(models.Model):
    name = models.CharField(max_length=25, verbose_name=_("Name"))
    permissions = models.ManyToManyField(
        to=Permission, verbose_name=_("Permissions"), limit_choices_to=limit
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def group_help_text(self):
        perm_name_list = [gettext(p.name) for p in self.permissions.all()]
        return f"\n{self.name}:\n" + "\n".join(
            [f"- {n}" for n in sorted(perm_name_list)]
        )
