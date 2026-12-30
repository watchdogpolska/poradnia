import logging
from collections import OrderedDict

from ajax_datatable import AjaxDatatableView
from dal import autocomplete
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Prefetch, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.functional import cached_property
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import TemplateView, UpdateView
from django.views.generic.detail import DetailView
from django_filters.views import FilterView

from poradnia.cases.filters import MobileCaseFilter, StaffCaseFilter, UserCaseFilter
from poradnia.cases.forms import (
    CaseCloseForm,
    CaseForm,
    CaseGroupPermissionForm,
    CaseMergeForm,
)
from poradnia.cases.models import Case, PermissionGroup
from poradnia.events.forms import EventForm
from poradnia.judgements.views import CourtCaseForm
from poradnia.letters.forms import AddLetterForm, AttachmentsFieldForm
from poradnia.letters.models import Attachment, Letter
from poradnia.records.models import Record
from poradnia.users.views import PermissionMixin
from poradnia.utils.guardian_helpers import RaisePermissionRequiredMixin
from poradnia.utils.view_mixins import (
    NoRowDetailsMixin,
    SelectRelatedMixin,
    UserFormKwargsMixin,
)

logger = logging.getLogger(__name__)


class SingleObjectPermissionMixin(RaisePermissionRequiredMixin):
    def get_permission_object(self):
        return self.object

    @cached_property
    def object(self):
        return super().get_object(self.get_queryset())

    def get_object(self, queryset=None):
        return self.object


class CaseRecordsMixin(SingleObjectPermissionMixin, SelectRelatedMixin):
    model = Case
    select_related = ["created_by", "modified_by", "advice", "deadline"]
    select_record_related = [
        "letter__created_by",
        "letter",
        "letter__modified_by",
        "event__created_by",
        "event",
        "event__modified_by",
    ]
    permission_required = ["cases.can_view"]
    accept_global_perms = True

    def get_prefetch_record_related(self):
        return [
            Prefetch(
                "letter__attachment_set",
                queryset=Attachment.objects.only(
                    "id",
                    "letter_id",
                    "attachment",
                ),
            )
        ]

    def get_record_list(self):
        return (
            Record.objects.filter(case=self.object)
            .for_user(self.request.user)
            .select_related(*self.select_record_related)
            .prefetch_related(*self.get_prefetch_record_related())
            .all()
        )

    def get_court_signatures(self):
        signatures = self.object.courtcase_set.select_related("court")
        if not self.request.user.is_staff:
            signatures = signatures.filter(created_by=self.request.user)
        return signatures.order_by("pk")


class MobileCaseDetailView(CaseRecordsMixin, DetailView):
    template_name = "mobile/case.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            record_list=self.get_record_list(),
            court_signatures=self.get_court_signatures(),
            **kwargs,
        )


class CaseDetailView(CaseRecordsMixin, DetailView):
    template_name = "cases/case_detail.html"

    def get_forms(self):
        forms = OrderedDict()
        forms["letter"] = {
            "title": _("Letter"),
            "form": AddLetterForm(user=self.request.user, case=self.object),
            "attachments_form": AttachmentsFieldForm(),
        }
        if self.request.user.is_staff:
            forms["event"] = {
                "title": _("Event"),
                "form": EventForm(
                    user=self.request.user, case=self.object, prefix="event"
                ),
            }
        forms["court"] = {
            "title": _("Court Case"),
            "form": CourtCaseForm(user=self.request.user, case=self.object),
        }
        return forms

    def get_next_and_prev(self):
        # Get next or prev objects
        try:
            next = self.object.get_next_for_user(self.request.user)
        except Case.DoesNotExist:
            next = None

        # Get next or prev objects
        try:
            previous = self.object.get_prev_for_user(self.request.user)
        except Case.DoesNotExist:
            previous = None
        return next, previous

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        context["forms"] = self.get_forms()
        context["record_list"] = self.get_record_list()
        context["casegroup_form"] = CaseGroupPermissionForm(
            case=self.object, user=self.request.user
        )
        context["permissions_help_text"] = "\n".join(
            [group.group_help_text for group in PermissionGroup.objects.all()]
        )
        context["next"], context["previous"] = self.get_next_and_prev()
        context["similar_cases_enabled"] = bool(settings.N8N_SIMILAR_CASES_WEBHOOK)
        return context


class CaseListView(PermissionMixin, SelectRelatedMixin, FilterView):
    model = Case
    paginate_by = 25
    select_related = ["client"]

    def get_filterset_class(self, *args, **kwargs):
        return StaffCaseFilter if self.request.user.is_staff else UserCaseFilter

    def get_filterset_kwargs(self, *args, **kwargs):
        kw = super().get_filterset_kwargs(*args, **kwargs)
        kw["user"] = self.request.user
        return kw

    def get_queryset(self, *args, **kwargs):  # TODO: Mixins
        qs = super().get_queryset(*args, **kwargs)
        if self.request.user.is_staff:
            qs = qs.with_involved_staff()
        if self.request.user.is_staff:
            qs = qs.with_advice_status()
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["statuses"] = Case.STATUS
        return context


class MobileCaseListView(CaseListView):
    def get_filterset_class(self):
        return MobileCaseFilter

    def get_filterset_kwargs(self, filterset_class):
        kwargs = super().get_filterset_kwargs(filterset_class)
        data = self.request.GET.copy()
        if data.get("status") not in dict(MobileCaseFilter.STATUS_CHOICES):
            data["status"] = "open"
        if data.get("o") not in dict(MobileCaseFilter.SORT_CHOICES):
            data["o"] = "-created_on"
        kwargs["data"] = data
        return kwargs

    def get_queryset(self):
        queryset = super().get_queryset().select_related("deadline")
        # The list is already limited to cases the user can view; clients only
        # see attachments of sent letters (as in Attachment.objects.for_user).
        attachments = Attachment.objects.filter(letter__case=OuterRef("pk"))
        if not self.request.user.is_staff:
            queryset = queryset.with_involved_staff()
            attachments = attachments.filter(letter__status=Letter.STATUS.done)
        return queryset.annotate(has_attachments=Exists(attachments))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.filterset.data.copy()
        params["status"] = "all"
        counts = MobileCaseFilter(
            data=params, queryset=self.filterset.queryset, user=self.request.user
        ).qs.aggregate(
            open=Count("pk", filter=~Q(status=Case.STATUS.closed)),
            unassigned=Count("pk", filter=Q(status=Case.STATUS.free)),
            in_progress=Count(
                "pk", filter=Q(status__in=MobileCaseFilter.IN_PROGRESS_STATUSES)
            ),
            closed=Count("pk", filter=Q(status=Case.STATUS.closed)),
        )
        context["case_status_counts"] = counts
        context["active_case_status"] = self.filterset.data.get("status")
        return context


class CaseTableView(PermissionMixin, TemplateView):
    """
    View for displaying template with Cases table.
    """

    template_name = "cases/case_table.html"

    def get_context_data(self, *args, **kwargs):
        context = super().get_context_data(**kwargs)
        context["header_label"] = mark_safe(_("Cases search table"))
        context["ajax_datatable_url"] = reverse("cases:case_table_ajax_data")
        context["statuses"] = Case.STATUS
        context["involved_staff"] = [
            (None, _("All")),
        ] + list(Case.objects.involved_staff().values_list("id", "nicename"))
        return context


class CaseAjaxDatatableView(PermissionMixin, NoRowDetailsMixin, AjaxDatatableView):
    """
    View to provide table list of all Cases with ajax data.
    """

    model = Case
    title = "Cases"
    initial_order = [
        ["id", "desc"],
    ]
    length_menu = [[200, 20, 50, 100], [200, 20, 50, 100]]
    search_values_separator = "|"
    # The rows show more fields than the columns name, e.g. advice.visible.
    # Loading only the named ones means another query for every row.
    disable_queryset_optimization_only = True

    column_defs = [
        {
            "name": "id",
            "visible": True,
            "title": _("Number"),
        },
        {
            "name": "status",
            "visible": True,
            "searchable": False,
            "orderable": False,
            "title": _("S"),
        },
        {
            "name": "name",
            "visible": True,
            "title": _("Subject"),
        },
        {
            "name": "handled",
            "visible": False,  # needded to speed up calculation of other columns
            "searchable": False,
            "orderable": False,
            "title": _("Handled"),
        },
        {
            "name": "advice_subject",
            "visible": True,
            "foreign_field": "advice__subject",
            "searchable": True,
            "orderable": True,
            "title": (_("Tag") + " - " + _("Subject")),
        },
        {
            "name": "involved_staff",
            "title": _("Involved staff"),
            "placeholder": True,
            "searchable": False,
            "orderable": False,
            "className": "highlighted",
        },
        {
            "name": "deadline_str",
            "visible": True,
            "title": _("Deadline date"),
        },
        {
            "name": "client_pretty_name",
            "visible": True,
            "title": _("Client"),
        },
        {
            "name": "last_action_str",
            "visible": True,
            "title": _("Last action"),
            "width": 80,
        },
        {
            "name": "letter_count_for_user",
            "visible": True,
            "searchable": False,
            "orderable": False,
            "title": _("Letter count"),
        },
        {
            "name": "created_on_str",
            "visible": True,
            "title": _("Created on"),
            "width": 80,
        },
    ]

    def prepare_results(self, request, qs):
        # The library passes a Page. Iterating it here turns its rows into a list
        # that the library then reuses, so they are not fetched twice.
        self.letter_counts = Letter.objects.for_user(request.user).count_by_case(qs)
        return super().prepare_results(request, qs)

    def customize_row(self, row, obj):
        row["name"] = obj.render_case_link(self.request.user)
        # row["name"] = obj.render_case_link_formatted(self.request.user)
        row["status"] = obj.render_status()
        # row["handled"] = obj.render_handled()
        row["involved_staff"] = obj.render_involved_staff()
        row["deadline_str"] = (
            f"""<span class="badge text-bg-warning">
            <i class="fa-brands fa-gripfire"></i>{obj.deadline_str[:10]}</span>"""
            if obj.deadline_str
            else ""
        )
        try:
            row["advice_subject"] = obj.advice.render_advice_link()
        except Case.advice.RelatedObjectDoesNotExist:
            row["advice_subject"] = ""
        row["letter_count_for_user"] = self.letter_counts.get(obj.pk, 0)
        return

    def get_initial_queryset(self, request=None):
        qs = super().get_initial_queryset(request)
        qs = qs.ajax_status_filter(self.request)
        qs = qs.ajax_boolean_filter(self.request, "handled_", "handled")
        qs = qs.ajax_has_tag_filter(self.request)
        qs = qs.ajax_has_deadline_filter(self.request)
        qs = qs.ajax_involved_staff_filter(self.request)
        qs = qs.with_ai_review_flags()
        qs = qs.ajax_boolean_filter(self.request, "has_ai_articles_", "has_ai_articles")
        qs = qs.ajax_boolean_filter(
            self.request, "has_ai_articles_to_review_", "has_ai_articles_to_review"
        )
        qs = qs.ajax_boolean_filter(
            self.request, "has_ai_similar_cases_", "has_ai_similar_cases"
        )
        qs = qs.ajax_boolean_filter(
            self.request,
            "has_ai_similar_cases_to_review_",
            "has_ai_similar_cases_to_review",
        )
        qs = qs.ajax_boolean_filter(
            self.request, "has_ai_tag_suggestion_", "has_ai_tag_suggestion"
        )
        return (
            qs.for_user(user=self.request.user)
            .with_involved_staff()
            .with_formatted_datetime("created_on", timezone.get_default_timezone())
            .with_formatted_datetime("last_action", timezone.get_default_timezone())
            .with_formatted_deadline()
            .with_user_pretty_name_str("client")
        )


class CaseUpdateView(UserFormKwargsMixin, SingleObjectPermissionMixin, UpdateView):
    form_class = CaseForm
    template_name = "cases/case_form.html"
    model = Case
    permission_required = ["cases.can_change_case"]

    def form_valid(self, form):
        obj = form.save()
        messages.success(
            self.request, _('Successful updated "%(object)s".') % {"object": obj}
        )
        return redirect(obj)


class CaseCloseView(RaisePermissionRequiredMixin, UserFormKwargsMixin, UpdateView):
    form_class = CaseCloseForm
    permission_required = ["cases.can_close_case"]
    template_name = "cases/case_close.html"
    model = Case

    def form_valid(self, form):
        obj = form.save()
        messages.success(
            self.request, _('Successfully closed "%(object)s".') % {"object": obj}
        )
        return redirect(obj)


class CaseReopenView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, pk):
        case = get_object_or_404(
            Case.objects.for_user(request.user).select_for_update(), pk=pk
        )
        if not request.user.is_staff or not request.user.has_perm(
            "cases.can_close_case", case
        ):
            raise PermissionDenied

        # A stale POST (case already reopened elsewhere) is a no-op, so only
        # report success when this request actually reopened it.
        if case.status == Case.STATUS.closed:
            case.reopen(actor=request.user)
            messages.success(
                request, _('Successfully reopened "%(object)s".') % {"object": case}
            )
        return redirect(case)


class CaseMergeView(RaisePermissionRequiredMixin, UserFormKwargsMixin, UpdateView):
    form_class = CaseMergeForm
    permission_required = ["cases.can_merge_case"]
    template_name = "cases/case_merge.html"
    model = Case

    def form_valid(self, form):
        obj = form.save()
        messages.success(
            self.request, _('Successfully merged "%(object)s".') % {"object": obj}
        )
        return redirect(obj)


# n8n can call back as soon as it gets the request, so the row it asks for
# must be saved by then.
@method_decorator(transaction.non_atomic_requests, name="dispatch")
class CaseSearchArticlesView(SingleObjectPermissionMixin, DetailView):
    model = Case
    permission_required = ["cases.can_change_case"]
    http_method_names = ["post"]
    direct_search = False

    def post(self, request, *args, **kwargs):
        success = self.object.search_articles_for_case(direct_search=self.direct_search)
        if success:
            if self.direct_search:
                messages.success(
                    request,
                    _('Article search started for "%(object)s".')
                    % {"object": self.object},
                )
            else:
                messages.success(
                    request,
                    _('Article classification and search started for "%(object)s".')
                    % {"object": self.object},
                )
        else:
            messages.error(
                request,
                _(
                    'Article search request failed for "%(object)s".'
                    " Please try again later."
                )
                % {"object": self.object},
            )
        return redirect(self.object)


# n8n can call back as soon as it gets the request, so the row it asks for
# must be saved by then.
@method_decorator(transaction.non_atomic_requests, name="dispatch")
class CaseFindSimilarCasesView(SingleObjectPermissionMixin, DetailView):
    model = Case
    permission_required = ["cases.can_change_case"]
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        ok, code = self.object.find_similar_cases(requested_by=request.user)
        if code == "no_institution_kind":
            messages.warning(
                request,
                _("Tag the case first – the institution kind is missing."),
            )
        elif code == "no_scope":
            messages.warning(request, _("Tag the case first – the scope is missing."))
        elif code == "out_of_scope":
            messages.warning(
                request,
                _("The case is out of scope – there are no similar cases to compare."),
            )
        elif code == "no_client_text":
            messages.warning(
                request,
                _("There are no messages from the client – nothing to compare."),
            )
        elif ok:
            messages.success(
                request,
                _('Similar closed cases search started for "%(object)s".')
                % {"object": self.object},
            )
        else:
            messages.error(
                request,
                _(
                    'Similar closed cases search request failed for "%(object)s".'
                    " Please try again later."
                )
                % {"object": self.object},
            )
        return redirect(self.object)


# n8n can call back as soon as it gets the request, so the row it asks for
# must be saved by then.
@method_decorator(transaction.non_atomic_requests, name="dispatch")
class CaseRequestAiTagsView(SingleObjectPermissionMixin, DetailView):
    model = Case
    permission_required = ["cases.can_change_case"]
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        try:
            success = self.object.request_ai_tags_for_case()
        except ImproperlyConfigured:
            logger.exception(
                "AI tagging is not configured (case pk=%s)", self.object.pk
            )
            success = False
        if success:
            messages.success(
                request,
                _('AI tagging started for "%(object)s".') % {"object": self.object},
            )
        else:
            messages.error(
                request,
                _('AI tagging request failed for "%(object)s". Please try again later.')
                % {"object": self.object},
            )
        advice = getattr(self.object, "advice", None)
        return redirect(advice if advice else self.object)


class CaseAdviceSummaryModalView(SingleObjectPermissionMixin, DetailView):
    """Popup fetched by cases/_advice_summary_button.html (base.html JS)."""

    model = Case
    template_name = "cases/_advice_summary_modal.html"
    permission_required = ["cases.can_view"]
    accept_global_perms = True

    def get_queryset(self):
        return super().get_queryset().select_related("advice")

    def get(self, request, *args, **kwargs):
        # Advice is staff-only data - same gate as case_detail.html.
        if not request.user.is_staff:
            raise PermissionDenied
        advice = getattr(self.object, "advice", None)
        if advice is None:
            raise Http404
        return render(request, self.template_name, {"advice": advice})


class CaseAutocomplete(autocomplete.AlightQuerySetView):
    def get_queryset(self):
        qs = Case.objects.for_user(self.request.user).all()

        if self.q:
            q = Q(name__icontains=self.q)
            if self.q.isnumeric():
                q = q | Q(pk=self.q)
            qs = qs.filter(q)
        return qs
