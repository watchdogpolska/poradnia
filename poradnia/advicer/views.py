from ajax_datatable import AjaxDatatableView
from ajax_datatable.filters import build_column_filter
from dal import autocomplete
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.contenttypes.models import ContentType
from django.db.models import BooleanField, F, Q, Value, When
from django.db.models import Case as DjCase
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.text import capfirst
from django.utils.translation import gettext_lazy as _
from django.views.generic import CreateView, DetailView, TemplateView, UpdateView, View
from django.views.generic.detail import SingleObjectMixin
from django_filters.views import FilterView

from poradnia.cases.models import Case
from poradnia.users.models import User
from poradnia.users.utils import PermissionMixin
from poradnia.utils.action_views import ActionMessageMixin, ActionView, FormInitialMixin
from poradnia.utils.mixins import ExprAutocompleteMixin
from poradnia.utils.utils import get_numeric_param
from poradnia.utils.view_mixins import (
    FormValidMessageMixin,
    NoRowDetailsMixin,
    SelectRelatedMixin,
    StaffuserRequiredMixin,
    UserFormKwargsMixin,
)

from .filters import AdviceFilter
from .forms import AdviceForm
from .models import Advice, Area, InstitutionKind, Issue, PersonKind, Scope

ORDERING_TEXT = _("Ordering")


class VisibleMixin:
    def get_queryset(self, *args, **kwargs):
        qs = super().get_queryset(*args, **kwargs)
        return qs.visible()


class AdviceList(
    StaffuserRequiredMixin,
    PermissionMixin,
    SelectRelatedMixin,
    VisibleMixin,
    FilterView,
):
    model = Advice
    filterset_class = AdviceFilter
    select_related = [
        "person_kind",
        "created_by",
        "advicer",
        "institution_kind",
        "case__client",
    ]
    paginate_by = 25
    raise_exception = True


class AdviceTableView(PermissionMixin, TemplateView):
    """
    View for displaying template with Advices table.
    """

    template_name = "advicer/advice_table.html"

    def get_context_data(self, *args, **kwargs):
        context = super().get_context_data(**kwargs)
        context["header_label"] = mark_safe(_("Advice search table"))
        context["ajax_datatable_url"] = reverse("advicer:advice_table_ajax_data")
        return context


class AdviceAjaxDatatableView(PermissionMixin, NoRowDetailsMixin, AjaxDatatableView):
    """
    View to provide table list of all Advices with ajax data.
    """

    model = Advice
    title = "Advices"
    initial_order = [
        ["created_on_str", "desc"],
    ]
    length_menu = [[20, 50, 100], [20, 50, 100]]
    search_values_separator = "|"

    column_defs = [
        {
            "name": "created_on_str",
            "visible": True,
            "width": 80,
            "title": _("Created on"),
        },
        {
            "name": "subject",
            "visible": True,
            "title": _("Subject"),
        },
        {
            "name": "comment",
            "visible": True,
            "title": _("Comment"),
        },
        {
            "name": "scope_name",
            "visible": True,
            "choices": True,
            "autofilter": True,
            "foreign_field": "scope__name",
            "defaultContent": "",
            "title": _("Scope"),
        },
        {
            "name": "issues",
            "visible": True,
            "choices": True,
            "autofilter": True,
            "title": _("Issues"),
            "m2m_foreign_field": "issues__name",
        },
        {
            "name": "area",
            "visible": True,
            "choices": True,
            "autofilter": True,
            "title": _("Areas"),
            "m2m_foreign_field": "area__name",
        },
        {
            "name": "case_name",
            "visible": True,
            "foreign_field": "case__name",
            "defaultContent": "",
            "title": (_("Case") + " - " + _("Subject")),
        },
        {
            "name": "person_kind_name",
            "visible": True,
            "choices": True,
            "autofilter": True,
            "foreign_field": "person_kind__name",
            "defaultContent": "",
            "title": _("Type of person who reporting the advice"),
        },
        {
            "name": "institution_kind_name",
            "visible": True,
            "choices": True,
            "autofilter": True,
            "foreign_field": "institution_kind__name",
            "defaultContent": "",
            "title": _("Institution kind"),
        },
        {
            "name": "advicer_name",
            "choices": True,
            "autofilter": True,
            "visible": True,
            "foreign_field": "advicer__nicename",
            "title": _("Advicer"),
        },
        {
            "name": "grant_on_str",
            "visible": True,
            "width": 80,
            "title": _("Grant on"),
        },
        {
            "name": "jst_name",
            "visible": True,
            "title": _("Unit of administrative division"),
        },
        {
            "name": "helped",
            "visible": True,
            "searchable": False,
            "orderable": True,
            "title": _("H?"),
        },
        {
            "name": "visible",
            "searchable": False,
            "orderable": True,
            "visible": True,
            "title": _("V."),
        },
    ]

    # Columns that fall back to the advice's (non-rejected) AI suggestion when
    # the real field is empty: column name -> (Advice field, which is also the
    # ai_assistant_tags key; tag model; is_m2m). The fallback is both rendered
    # (with an "AI" badge) and matched by the column filter.
    AI_FALLBACK_COLUMNS = {
        "scope_name": ("scope", Scope, False),
        "issues": ("issues", Issue, True),
        "area": ("area", Area, True),
        "person_kind_name": ("person_kind", PersonKind, False),
        "institution_kind_name": ("institution_kind", InstitutionKind, False),
    }

    def _ai_tag_names(self, model):
        """{pk: name} for ``model``, loaded once per request."""
        cache = self.__dict__.setdefault("_ai_tag_names_cache", {})
        if model not in cache:
            cache[model] = dict(model.objects.values_list("pk", "name"))
        return cache[model]

    def _render_ai_fallback(self, obj, key, model):
        tags = obj.table_ai_tags
        if obj.table_ai_rejected or not isinstance(tags, dict):
            return ""
        value = tags.get(key)
        ids = value if isinstance(value, list) else [value]
        names_by_pk = self._ai_tag_names(model)
        names = sorted(names_by_pk[pk] for pk in ids if pk in names_by_pk)
        if not names:
            return ""
        return format_html(
            "<em>{}</em>"
            '<sup class="ms-1 text-body-secondary fw-semibold" title="{}">AI'
            '<span class="visually-hidden"> ({})</span></sup>',
            ", ".join(names),
            _("AI suggestion"),
            _("AI suggestion"),
        )

    def customize_row(self, row, obj):
        row["subject"] = obj.render_advice_link()
        row["case_name"] = (
            obj.case.render_case_link(self.request.user) if obj.case else ""
        )
        row["helped"] = obj.render_helped()
        row["visible"] = obj.render_visible()
        for column, (key, model, _is_m2m) in self.AI_FALLBACK_COLUMNS.items():
            if not row.get(column):
                row[column] = self._render_ai_fallback(obj, key, model)
        return

    # Extra filter choices for the AI fallback columns. Values can't collide
    # with tag names in practice (tags are named by staff in Polish).
    EMPTY_CHOICE = "__empty__"
    EMPTY_NO_AI_CHOICE = "__empty_no_ai__"

    def list_autofilter_choices(self, request, column_spec, field, initial_value):
        choices = super().list_autofilter_choices(
            request, column_spec, field, initial_value
        )
        if column_spec["name"] in self.AI_FALLBACK_COLUMNS:
            choices = [
                (self.EMPTY_CHOICE, str(_("(empty)"))),
                (self.EMPTY_NO_AI_CHOICE, str(_("(empty, no AI suggestion)"))),
            ] + list(choices)
        return choices

    @staticmethod
    def _field_empty_q(field, is_m2m):
        if is_m2m:
            return ~Q(pk__in=getattr(Advice, field).through.objects.values("advice_id"))
        return Q(**{f"{field}__isnull": True})

    @staticmethod
    def _ai_suggests_q(key, pks, is_m2m):
        """Q: the non-rejected AI suggestion under ``key`` names one of ``pks``."""
        if not pks:
            return Q(pk__in=[])
        if is_m2m:
            suggested = Q()
            for pk in pks:
                suggested |= Q(**{f"ai_assistant_tags__{key}__contains": pk})
        else:
            suggested = Q(**{f"ai_assistant_tags__{key}__in": pks})
        return suggested & Q(ai_tags_request__rejected_at__isnull=True)

    def _ai_column_filter(self, column_name, values):
        """
        Q for the AI fallback columns: the searched tag names match either the
        real field or, when it's empty, the non-rejected AI suggestion. The
        EMPTY_* choices match an empty real field (with/without a usable AI
        suggestion, i.e. the same rule the cell rendering uses).
        """
        field, model, is_m2m = self.AI_FALLBACK_COLUMNS[column_name]
        empty = self._field_empty_q(field, is_m2m)
        names = [
            v for v in values if v not in (self.EMPTY_CHOICE, self.EMPTY_NO_AI_CHOICE)
        ]
        result = Q(pk__in=[])
        if self.EMPTY_CHOICE in values:
            result |= empty
        if self.EMPTY_NO_AI_CHOICE in values:
            has_ai = self._ai_suggests_q(field, list(self._ai_tag_names(model)), is_m2m)
            # Subquery, not ~has_ai: NOT over JSON lookups on a NULL
            # ai_assistant_tags evaluates to NULL and would drop those rows.
            result |= empty & ~Q(pk__in=Advice.objects.filter(has_ai).values("pk"))
        if names:
            result |= build_column_filter(
                column_name,
                self.column_obj(column_name),
                self.column_spec_by_name(column_name),
                names if len(names) > 1 else names[0],
                False,
            ) or Q(pk__in=[])
            pks = list(
                model.objects.filter(name__in=names).values_list("pk", flat=True)
            )
            result |= empty & self._ai_suggests_q(field, pks, is_m2m)
        return result

    def filter_queryset_by_column(self, column_name, search_value, qs):
        if column_name not in self.AI_FALLBACK_COLUMNS:
            return super().filter_queryset_by_column(column_name, search_value, qs)
        # Mirrors the value splitting in AjaxDatatableView._filter_queryset.
        if self.search_values_separator:
            values = [
                t.strip() for t in search_value.split(self.search_values_separator)
            ]
        else:
            values = [search_value]
        return qs.filter(self._ai_column_filter(column_name, values))

    def _apply_helped_filter(self, qs):
        helped_filter = []
        for param, value in [("helped_yes", True), ("helped_no", False)]:
            if get_numeric_param(self.request, param):
                helped_filter.append(value)
        if helped_filter:
            helped_query = Q(helped__in=helped_filter)
        else:
            helped_query = Q(helped__isnull=True)
        if get_numeric_param(self.request, "helped_blank"):
            return qs.filter(helped_query | Q(helped__isnull=True))
        return qs.filter(helped_query & Q(helped__isnull=False))

    def _apply_visible_filter(self, qs):
        visble_filter = []
        for param, value in [("visible_yes", True), ("visible_no", False)]:
            if get_numeric_param(self.request, param):
                visble_filter.append(value)
        if visble_filter:
            return qs.filter(visible__in=visble_filter)
        return qs.filter(visible__isnull=True)

    def _apply_nullable_bool_filter(self, qs, param_yes, param_no, field):
        yes = get_numeric_param(self.request, param_yes)
        no = get_numeric_param(self.request, param_no)
        if yes and no:
            return qs
        if yes:
            return qs.filter(**{field: True})
        if no:
            return qs.filter(Q(**{field: False}) | Q(**{f"{field}__isnull": True}))
        return qs.none()

    def get_initial_queryset(self, request=None):
        qs = super().get_initial_queryset(request).select_related().prefetch_related()
        qs = self._apply_helped_filter(qs)
        qs = self._apply_visible_filter(qs)
        qs = self._apply_nullable_bool_filter(
            qs, "interesting_case_yes", "interesting_case_no", "interesting_case"
        )
        qs = self._apply_nullable_bool_filter(
            qs, "for_knowledge_base_yes", "for_knowledge_base_no", "for_knowledge_base"
        )
        qs = qs.with_ai_review_flags()
        qs = self._apply_nullable_bool_filter(
            qs,
            "has_ai_tag_suggestion_yes",
            "has_ai_tag_suggestion_no",
            "has_ai_tag_suggestion",
        )
        qs = self._apply_nullable_bool_filter(
            qs,
            "has_ai_tag_suggestion_to_review_yes",
            "has_ai_tag_suggestion_to_review_no",
            "has_ai_tag_suggestion_to_review",
        )
        return (
            qs.for_user(user=self.request.user)
            .with_formatted_datetime("created_on", timezone.get_default_timezone())
            .with_formatted_datetime("grant_on", timezone.get_default_timezone())
            .with_jst_name_str()
            # Annotated (not read from the model fields) because the
            # library's optimize_queryset() applies .only(), which would
            # defer ai_assistant_tags and cost one query per row.
            .annotate(
                table_ai_tags=F("ai_assistant_tags"),
                table_ai_rejected=DjCase(
                    When(ai_tags_request__rejected_at__isnull=False, then=Value(True)),
                    default=Value(False),
                    output_field=BooleanField(),
                ),
            )
        )

    def get_column_defs(self, request):
        team_choices = set(
            User.objects.filter(is_staff=True)
            .order_by("nicename")
            .values_list("nicename", flat=True)
        )
        updated_choices = set(
            Advice.objects.filter(advicer__isnull=False).values_list(
                "advicer__nicename", flat=True
            )
        ).union(team_choices)
        choices = [(v, v) for v in sorted(updated_choices)]
        for col in self.column_defs:
            if col["name"] == "advicer_name":
                col["choices"] = choices
        return self.column_defs


class AdviceUpdate(
    StaffuserRequiredMixin,
    PermissionMixin,
    FormValidMessageMixin,
    UserFormKwargsMixin,
    VisibleMixin,
    UpdateView,
):
    model = Advice
    form_class = AdviceForm
    raise_exception = True

    def get_form_valid_message(self):
        return _("{0} updated!").format(self.object)


class AdviceCreate(
    StaffuserRequiredMixin,
    FormInitialMixin,
    UserFormKwargsMixin,
    LoginRequiredMixin,
    CreateView,
):
    model = Advice
    form_class = AdviceForm
    raise_exception = True

    def get_initial(self, *args, **kwargs):
        initial = super().get_initial(*args, **kwargs)
        if "case" in self.request.GET.dict():
            case = get_object_or_404(
                Case.objects.for_user(self.request.user), pk=self.request.GET["case"]
            )
            advicer = case.get_users_with_perms().filter(is_staff=True).first()
            initial["advicer"] = advicer
        return initial


class AdviceDelete(
    StaffuserRequiredMixin,
    PermissionMixin,
    ActionView,
    VisibleMixin,
    ActionMessageMixin,
):
    model = Advice
    success_url = reverse_lazy("advicer:list")
    success_message = _("{subject} deleted!")
    template_name_suffix = "_confirm_delete"
    raise_exception = True

    def action(self):
        Advice.objects.filter(pk=self.object.pk).update(visible=False)


class AdviceDetail(StaffuserRequiredMixin, PermissionMixin, VisibleMixin, DetailView):
    model = Advice
    raise_exception = True

    # added for easy debugging
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        return context


class AdviceAiTagsAcceptView(
    StaffuserRequiredMixin, PermissionMixin, VisibleMixin, SingleObjectMixin, View
):
    model = Advice
    raise_exception = True
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        tags_request = self.object.ai_tags_request
        if tags_request is None or not self.object.ai_assistant_tags:
            return render(
                request, "advicer/_ai_suggestion_table.html", {"object": self.object}
            )

        # "comment" is intentionally excluded: it's a human-authored field and
        # must never be overwritten by an AI suggestion.
        tags = self.object.ai_assistant_tags
        applied = {
            "subject": tags.get("subject"),
            "summary": tags.get("summary"),
            "person_kind": tags.get("person_kind"),
            "institution_kind": tags.get("institution_kind"),
            "issues": tags.get("issues") or [],
            "area": tags.get("area") or [],
        }
        if "jst" in tags:
            applied["jst"] = tags["jst"]
        # Suggestions stored before scope was tagged carry no "scope" key;
        # don't wipe an existing Advice.scope when applying one of those.
        if "scope" in tags:
            applied["scope"] = tags["scope"]

        self.object.subject = applied["subject"]
        self.object.summary = applied["summary"]
        self.object.person_kind_id = applied["person_kind"]
        self.object.institution_kind_id = applied["institution_kind"]
        if "jst" in applied:
            self.object.jst_id = applied["jst"]
        if "scope" in applied:
            self.object.scope_id = applied["scope"]
        self.object.modified_by = request.user
        self.object.save()
        self.object.issues.set(applied["issues"])  # replace, not merge
        self.object.area.set(applied["area"])  # replace, not merge

        tags_request.accepted_by = request.user
        tags_request.accepted_at = timezone.now()
        tags_request.save(update_fields=["accepted_by", "accepted_at", "updated_at"])

        content_type = ContentType.objects.get_for_model(Advice)
        LogEntry.objects.log_action(
            user_id=request.user.id,
            content_type_id=content_type.id,
            object_id=self.object.id,
            object_repr=str(self.object),
            action_flag=CHANGE,
            change_message=f"{{'applied_ai_assistant_tags': {applied}}}",
        )
        return render(
            request, "advicer/_ai_suggestion_table.html", {"object": self.object}
        )


class AdviceAiTagsRejectView(
    StaffuserRequiredMixin, PermissionMixin, VisibleMixin, SingleObjectMixin, View
):
    model = Advice
    raise_exception = True
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        reason = (request.POST.get("rejection_reason") or "").strip()
        if not reason:
            return HttpResponseBadRequest("rejection_reason is required")

        tags_request = self.object.ai_tags_request
        if tags_request is not None:
            tags_request.rejected_by = request.user
            tags_request.rejected_at = timezone.now()
            tags_request.rejection_reason = reason
            tags_request.save(
                update_fields=[
                    "rejected_by",
                    "rejected_at",
                    "rejection_reason",
                    "updated_at",
                ]
            )
        # Advice's own fields are intentionally untouched.
        return render(
            request, "advicer/_ai_suggestion_table.html", {"object": self.object}
        )


class AdviceTagHelpersView(StaffuserRequiredMixin, View):
    """Popup listing the tag helper of every choice an AdviceForm field offers.

    Mirrors the form: active scopes (plus the currently selected one, like
    the form keeps an already assigned inactive scope), issues/areas
    filtered by the selected scope exactly as their autocompletes are
    (ScopeFilteredAutocompleteMixin), and every person/institution kind
    the plain selects list. The selected scope comes from ``?scope=``.
    """

    # 403, not a login redirect: fetch() would follow the redirect and
    # inject the login page as the popup.
    raise_exception = True
    FIELD_MODELS = {
        "scope": Scope,
        "issues": Issue,
        "area": Area,
        "person_kind": PersonKind,
        "institution_kind": InstitutionKind,
    }
    SCOPE_FILTERED = ("issues", "area")

    def get(self, request, field):
        model = self.FIELD_MODELS.get(field)
        if model is None:
            raise Http404
        scope_id = request.GET.get("scope", "")
        scope = (
            Scope.objects.filter(pk=int(scope_id)).first()
            if scope_id.isdigit()
            else None
        )

        needs_scope = field in self.SCOPE_FILTERED and scope is None
        if needs_scope:
            qs = model.objects.none()
        elif field in self.SCOPE_FILTERED:
            qs = model.objects.filter(active=True, **scope.flags_filter())
        elif field == "scope" and scope is not None:
            qs = model.objects.filter(Q(active=True) | Q(pk=scope.pk))
        elif field == "scope":
            qs = model.objects.filter(active=True)
        else:
            qs = model.objects.all()
        items = qs.order_by("name").values_list("name", "tag_helper")

        return render(
            request,
            "advicer/_tag_helper_list_modal.html",
            {
                "field_label": capfirst(Advice._meta.get_field(field).verbose_name),
                "items": items,
                "needs_scope": needs_scope,
            },
        )


class ScopeFilteredAutocompleteMixin:
    """Limit results to the forwarded scope's matching, active Issues/Areas.

    Only applies when the widget forwards the ``scope_filtered`` marker
    (AdviceForm does); other users of the endpoint, like the advice list
    filter, keep getting unfiltered results, inactive entries included, so
    old advices tagged with them stay searchable. With the marker set but no
    valid scope selected, nothing is returned.
    """

    def get_queryset(self):
        qs = super().get_queryset()
        if not self.forwarded.get("scope_filtered"):
            return qs
        try:
            scope = Scope.objects.get(pk=int(self.forwarded.get("scope")))
        except (TypeError, ValueError, Scope.DoesNotExist):
            return qs.none()
        return qs.filter(active=True, **scope.flags_filter())


class IssueAutocomplete(
    StaffuserRequiredMixin,
    ScopeFilteredAutocompleteMixin,
    ExprAutocompleteMixin,
    autocomplete.AlightQuerySetView,
):
    model = Issue
    search_expr = [
        "name__icontains",
    ]


class AreaAutocomplete(
    StaffuserRequiredMixin,
    ScopeFilteredAutocompleteMixin,
    ExprAutocompleteMixin,
    autocomplete.AlightQuerySetView,
):
    model = Area
    search_expr = [
        "name__icontains",
    ]
