import re

from ajax_datatable import AjaxDatatableView
from allauth.account.models import EmailAddress
from allauth.core import ratelimit
from dal import autocomplete
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.urls import reverse, reverse_lazy
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from django.views.generic import (
    DetailView,
    FormView,
    RedirectView,
    TemplateView,
    UpdateView,
)
from django_filters.views import FilterView

from poradnia.cases.models import Case, CaseUserObjectPermission
from poradnia.utils.action_views import ActionMessageMixin, ActionView
from poradnia.utils.mixins import ExprAutocompleteMixin
from poradnia.utils.view_mixins import (
    NoRowDetailsMixin,
    StaffuserRequiredMixin,
    UserFormKwargsMixin,
)

from .filters import UserFilter
from .forms import AccountActivationResendForm, ProfileForm, UserForm
from .models import Profile, User
from .tokens import account_activation_token, get_user_from_uidb64
from .utils import PermissionMixin


class UserDetailView(PermissionRequiredMixin, DetailView):
    model = User
    slug_field = "username"
    slug_url_kwarg = "username"
    permission_required = "users.can_view_other"
    raise_exception = True

    def has_permission(self, *args, **kwargs):
        if self.kwargs["username"] == self.request.user.username:
            return True
        return super().has_permission(*args, **kwargs)

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            url = reverse(
                "users:user_info", kwargs={"username": self.kwargs["username"]}
            )
            return HttpResponseRedirect(url)
        else:
            raise PermissionDenied


class UserInfoView(DetailView):
    model = User
    slug_field = "username"
    slug_url_kwarg = "username"
    template_name = "users/user_info.html"
    fields = ["picture", "profile"]

    def get_queryset(self):
        queryset = super().get_queryset()
        return queryset.only(*self.fields)


class UserRedirectView(LoginRequiredMixin, RedirectView):
    permanent = False

    def get_redirect_url(self):
        return reverse("users:detail", kwargs={"username": self.request.user.username})


class AccountActivationView(FormView):
    """Lets the holder of an auto-created, unverified mailbox (from an
    anonymous case submission or inbound e-mail) prove ownership by setting
    a password - nothing case-related is shown or e-mailed before this."""

    template_name = "users/account_activate.html"
    form_class = SetPasswordForm
    success_url = reverse_lazy("cases:list")

    def dispatch(self, request, *args, **kwargs):
        rate_limited_response = ratelimit.consume_or_429(
            request, action="account_activation"
        )
        if rate_limited_response:
            return rate_limited_response
        self.activation_user = get_user_from_uidb64(kwargs["uidb64"])
        self.token_valid = (
            self.activation_user is not None
            and account_activation_token.check_token(
                self.activation_user, kwargs["token"]
            )
        )
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        if not self.token_valid:
            return self.render_to_response(self.get_context_data())
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if not self.token_valid:
            return self.render_to_response(self.get_context_data())
        return super().post(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.activation_user
        return kwargs

    def form_valid(self, form):
        form.save()
        # Setting a password here is only reachable by clicking the link we
        # e-mailed to this address, so it already proves mailbox ownership -
        # confirm allauth's EmailAddress here too, otherwise this user would
        # be able to set a password but still get blocked at their next
        # normal login by allauth's mandatory "please confirm your e-mail"
        # gate, since that login goes through allauth rather than this view.
        email_address, _created = EmailAddress.objects.get_or_create(
            user=self.activation_user, email=self.activation_user.email
        )
        email_address.set_verified()
        email_address.set_as_primary(conditional=True)
        login(
            self.request,
            self.activation_user,
            backend="django.contrib.auth.backends.ModelBackend",
        )
        messages.success(
            self.request, _("Your account is now active and your password is set.")
        )
        return HttpResponseRedirect(self.get_success_url())

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["token_valid"] = self.token_valid
        context["uidb64"] = self.kwargs["uidb64"]
        return context


class AccountActivationResendView(FormView):
    """Lets someone holding a stale activation link request a fresh one for
    the same account - the uid in the URL already identifies it, so no
    e-mail address needs to be typed in. Always shows the same generic
    confirmation regardless of whether the uid resolves to a real,
    still-unactivated account, so this can't be used to enumerate accounts
    the way NewCaseForm once could (see anonymous case-submission fix). The
    visible per-IP rate limit (action="account_activation_resend") guards
    against flooding the endpoint; a separate, silent per-account limit
    (action="account_activation_resend_target", checked only in
    form_valid and never affecting the response) caps how many activation
    e-mails a single guessed uid can be made to receive, without that cap
    itself becoming an observable signal."""

    template_name = "users/account_activation_resend.html"
    form_class = AccountActivationResendForm
    success_url = reverse_lazy("account_login")
    mobile_activation = False

    def dispatch(self, request, *args, **kwargs):
        rate_limited_response = ratelimit.consume_or_429(
            request, action="account_activation_resend"
        )
        if rate_limited_response:
            return rate_limited_response
        self.activation_user = get_user_from_uidb64(kwargs["uidb64"])
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        user = self.activation_user
        if user is not None and not user.has_usable_password():
            allowed = ratelimit.consume(
                self.request,
                action="account_activation_resend_target",
                key=str(user.pk),
            )
            if allowed:
                if self.mobile_activation:
                    User.objects.send_activation_email(user, mobile_activation=True)
                else:
                    User.objects.send_activation_email(user)
        messages.success(
            self.request,
            _(
                "Jeśli podany link dotyczy konta oczekującego na aktywację, "
                "wysłaliśmy na powiązany adres e-mail nowy link aktywacyjny."
            ),
        )
        return HttpResponseRedirect(self.get_success_url())


class UserUpdateView(LoginRequiredMixin, UpdateView):
    form_class = UserForm

    # we already imported User in the view code above, remember?
    model = User

    # send the user back to their own page after a successful update
    def get_success_url(self):
        return reverse("users:detail", kwargs={"username": self.request.user.username})

    def get_object(self):
        # Only get the User record for the user making the request
        return User.objects.get(username=self.request.user.username)


class ProfileUpdateView(UserFormKwargsMixin, LoginRequiredMixin, UpdateView):
    form_class = ProfileForm
    model = Profile

    def get_success_url(self):
        return reverse("users:detail", kwargs={"username": self.request.user.username})

    def get_object(self):
        # Only get the User record for the user making the request
        return Profile.objects.get_or_create(user=self.request.user)[0]


class UserListView(StaffuserRequiredMixin, PermissionMixin, FilterView):
    model = User
    slug_field = "username"
    slug_url_kwarg = "username"
    filterset_class = UserFilter
    paginate_by = 25
    IS_STAFF_FILTER = (
        (_("All users"), {}),
        (_("Staff"), {"is_staff": True}),
        ((_("Clients"), {"is_staff": False})),
    )

    def get_is_staff_choice(self):
        if "is_staff" not in self.request.GET:
            return 0
        if not self.request.GET["is_staff"].isdigit():
            return 0
        num = int(self.request.GET["is_staff"])
        if len(self.IS_STAFF_FILTER) < num:
            return 0
        return num

    def get_queryset(self, *args, **kwargs):
        qs = super().get_queryset(*args, **kwargs)
        qs = qs.filter(**self.IS_STAFF_FILTER[self.get_is_staff_choice()][1])
        qs = qs.with_case_count()
        qs = qs.with_case_count_assigned()
        # with_case_count/with_case_count_assigned's annotate+GROUP BY clears
        # the default User.Meta ordering, leaving row order up to MySQL's
        # plan - pin it back down so the page is deterministic.
        qs = qs.order_by("pk")
        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["is_staff"] = dict(
            choices=enumerate(self.IS_STAFF_FILTER), selected=self.get_is_staff_choice()
        )
        return context


class UserAutocomplete(
    PermissionMixin, ExprAutocompleteMixin, autocomplete.AlightQuerySetView
):
    model = User
    search_expr = [
        "first_name__icontains",
        "last_name__icontains",
        "username__icontains",
    ]


class UserDeassignView(
    LoginRequiredMixin,
    PermissionRequiredMixin,
    ActionMessageMixin,
    ActionView,
):
    model = User
    slug_field = "username"
    slug_url_kwarg = "username"
    permission_required = "cases.can_assign"
    success_message = _("{subject} deassigned")
    template_name_suffix = "_deassign"
    raise_exception = True

    def get_success_url(self):
        return self.object.get_absolute_url()

    def action(self):
        self.count = int(
            Case.objects.filter(caseuserobjectpermission__user=self.object)
            .exclude(client=self.object)
            .distinct()
            .count()
        )
        CaseUserObjectPermission.objects.filter(user=self.object).exclude(
            content_object__client=self.object
        ).delete()

    def get_success_message(self):
        return _("{object} deassigned from {count} cases").format(
            object=self.object, count=self.count
        )


class UserTableView(StaffuserRequiredMixin, PermissionMixin, TemplateView):
    """
    View for displaying template with Users table.
    """

    template_name = "users/user_table.html"

    def get_context_data(self, *args, **kwargs):
        context = super().get_context_data(**kwargs)
        context["header_label"] = mark_safe(_("Users search table"))
        context["ajax_datatable_url"] = reverse("users:users_table_ajax_data")
        return context


class UserAjaxDatatableView(
    StaffuserRequiredMixin, PermissionMixin, NoRowDetailsMixin, AjaxDatatableView
):
    """
    View to provide table list of all Users with ajax data.
    """

    model = User
    title = _("Users")
    initial_order = [
        ["username", "asc"],
    ]
    length_menu = [[20, 50, 100], [20, 50, 100]]
    search_values_separator = "|"

    column_defs = [
        {"name": "pk", "title": "ID", "visible": False},
        {
            "name": "username",
            "title": _("Username"),
            "visible": True,
            "searchable": True,
            "orderable": True,
        },
        {
            "name": "nicename",
            "title": _("Nice Name"),
            "visible": True,
            "searchable": True,
            "orderable": True,
        },
        {
            "name": "email",
            "title": _("Email"),
            "visible": True,
            "searchable": True,
            "orderable": True,
        },
        {
            "name": "is_staff",
            "title": _("Staff"),
            "visible": True,
            "searchable": True,
            # (value, label) pairs.
            "choices": [(1, _("Yes")), (0, _("No"))],
        },
        {
            "name": "case_count",
            "title": _("Client cases") + " (e.g. x, >y)",
            "visible": True,
            "searchable": True,
            "orderable": True,
        },
        {
            "name": "case_assigned_sum",
            "title": _("Assigned cases sum") + " (e.g. x, >y)",
            "visible": True,
            "searchable": True,
            "orderable": True,
        },
        {
            "name": "case_assigned_moderated",
            "title": _("Moderated"),
            "visible": True,
            "searchable": True,
            "orderable": True,
        },
        {
            "name": "case_assigned_active",
            "title": _("Active_"),
            "visible": True,
            "searchable": True,
            "orderable": True,
        },
        {
            "name": "case_assigned_closed",
            "title": _("Closed"),
            "visible": True,
            "searchable": True,
            "orderable": True,
        },
    ]

    def get_initial_queryset(self, request=None):
        qs = super().get_initial_queryset(request)
        qs = qs.with_case_count()
        qs = qs.with_case_count_assigned()
        return qs

    def filter_queryset_by_column(self, column_name, search_value, qs):
        """
        Allow simple boolean expressions in case columns, e.g. >10.
        """
        if (
            column_name
            in [
                "case_count",
                "case_assigned_sum",
                "case_assigned_moderated",
                "case_assigned_active",
                "case_assigned_closed",
            ]
            and search_value
        ):
            if (
                self.search_values_separator
                and self.search_values_separator in search_value
            ):
                search_values = [
                    t.strip() for t in search_value.split(self.search_values_separator)
                ]
            else:
                search_values = [search_value.strip()]

            column_filters = Q()
            for val in search_values:
                match = re.match(r"^(?P<operator>[<>!=]=?)?\s*(?P<value>\d+)$", val)
                if match:
                    operator = match.group("operator")
                    value = int(match.group("value"))
                    lookup = {
                        ">": "__gt",
                        ">=": "__gte",
                        "<": "__lt",
                        "<=": "__lte",
                        "=": "",
                        "!=": "",
                    }.get(operator, "")

                    # Handle `=` and `!=` separately - there's no builtin qs operator.
                    if operator == "!=":
                        column_filters |= ~Q(**{f"{column_name}{lookup}": value})
                    else:
                        column_filters |= Q(**{f"{column_name}{lookup}": value})

            if column_filters:
                return qs.filter(column_filters)

        return super().filter_queryset_by_column(column_name, search_value, qs)

    def customize_row(self, row, obj):
        row["username"] = format_html(
            '<a href="{}">{}</a>', obj.get_absolute_url(), obj.username
        )
