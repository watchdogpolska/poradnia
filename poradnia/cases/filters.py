import django_filters
from django.contrib.auth import get_user_model
from django.db.models import F
from django.utils.translation import gettext_lazy as _

from poradnia.users.filters import UserChoiceFilter
from poradnia.utils.mixins import CrispyApplyFilterMixin

from .models import Case


class NullDateRangeFilter(django_filters.DateRangeFilter):
    def __init__(self, none_label=None, *args, **kwargs):
        self.options[6] = (
            none_label or _("None"),
            lambda qs, name: qs.filter(**{"%s__isnull" % name: True}),
        )
        super().__init__(*args, **kwargs)


class CaseFilterMixin:
    def __init__(self, user=None, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)


class PermissionChoiceFilter(django_filters.ModelChoiceFilter):
    def __init__(self, *args, **kwargs):
        kwargs.update(
            dict(
                label=_("Has access by"),
                method=lambda qs, _, v: qs.for_assign(v),
                queryset=get_user_model().objects.filter(is_staff=True).all(),
            )
        )
        super().__init__(*args, **kwargs)


class StaffCaseFilter(
    CrispyApplyFilterMixin, CaseFilterMixin, django_filters.FilterSet
):
    name = django_filters.CharFilter(label=_("Subject"), lookup_expr="icontains")
    client = UserChoiceFilter(label=_("Client"))
    permission = PermissionChoiceFilter()
    handled = django_filters.BooleanFilter(label=_("Replied"))
    status = django_filters.MultipleChoiceFilter(label=_("Status"), choices=Case.STATUS)
    has_advice = django_filters.BooleanFilter(label=_("Advice registered/tagged"))
    o = django_filters.OrderingFilter(
        fields=[
            "last_action",
            "deadline",
            "pk",
            "client",
            "created_on",
            "last_send",
            "last_action",
            "last_received",
        ],
        initial="last_action",
        help_text=None,
        field_labels={
            "deadline": _("Dead-line"),
            "pk": _("ID"),
            "client": _("Client"),
            "created_on": _("Created on"),
            "last_send": _("Last send"),
            "last_action": _("Default"),
            "last_received": _("Last received"),
        },
    )

    def __init__(self, *args, **kwargs):
        kwargs["queryset"] = kwargs.pop("queryset").order_by(
            "-%s" % (Case.STAFF_ORDER_DEFAULT_FIELD), "-pk"
        )
        super().__init__(*args, **kwargs)

    @property
    def form(self):
        form = super().form
        form.helper.include_media = True
        return form

    class Meta:
        model = Case
        fields = ["id", "status", "client", "name", "has_project"]


class UserCaseFilter(CrispyApplyFilterMixin, CaseFilterMixin, django_filters.FilterSet):
    def __init__(self, *args, **kwargs):
        kwargs["queryset"] = kwargs.pop("queryset").order_by(
            "-%s" % (Case.USER_ORDER_DEFAULT_FIELD)
        )
        super().__init__(*args, **kwargs)

    name = django_filters.CharFilter(label=_("Subject"), lookup_expr="icontains")
    created_on = django_filters.DateRangeFilter(label=_("Created on"))
    last_send = django_filters.DateRangeFilter(label=_("Last send"))
    o = django_filters.OrderingFilter(
        fields=["last_send", "pk", "created_on"],
        help_text=None,
        initial="last_send",
        field_labels={
            "last_send": _("Last send"),
            "pk": _("ID"),
            "created_on": _("Created on"),
        },
    )

    class Meta:
        model = Case
        fields = ["name", "created_on", "last_send"]
        order_by_field = "last_send"


class MobileCaseFilter(UserCaseFilter):
    SORT_CHOICES = (
        ("-created_on", _("Newest first")),
        ("created_on", _("Oldest first")),
        ("-last_send", _("Last reply")),
    )
    STATUS_CHOICES = (
        ("open", _("Open cases")),
        ("unassigned", _("Unassigned cases")),
        ("in_progress", _("Cases in progress")),
        (Case.STATUS.closed, _("Closed cases")),
        ("all", _("All cases")),
    )
    name = django_filters.CharFilter(label=_("Case subject"), lookup_expr="icontains")
    created_on = django_filters.DateRangeFilter(
        label=_("Submission date"), empty_label=_("Any time")
    )
    last_send = django_filters.DateRangeFilter(
        label=_("Reply date"), empty_label=_("Any time")
    )
    o = django_filters.OrderingFilter(
        label=_("Sort order"),
        choices=SORT_CHOICES,
        empty_label=None,
        method="filter_order",
    )
    status = django_filters.ChoiceFilter(
        label=_("Status"),
        choices=STATUS_CHOICES,
        empty_label=None,
        method="filter_status",
    )
    # Same grouping as the status badge in mobile/case_status.html.
    IN_PROGRESS_STATUSES = (Case.STATUS.assigned, Case.STATUS.moderated)

    def filter_status(self, queryset, name, value):
        if value == "open":
            return queryset.exclude(status=Case.STATUS.closed)
        if value == "unassigned":
            return queryset.filter(status=Case.STATUS.free)
        if value == "in_progress":
            return queryset.filter(status__in=self.IN_PROGRESS_STATUSES)
        if value == "all":
            return queryset
        return queryset.filter(status=value)

    def filter_order(self, queryset, name, value):
        order = value[0]
        if order == "-last_send":
            return queryset.order_by(F("last_send").desc(nulls_last=True), "-pk")
        return queryset.order_by(order, "pk" if order == "created_on" else "-pk")
