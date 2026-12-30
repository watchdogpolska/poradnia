from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.http import HttpResponseRedirect
from django.shortcuts import reverse
from django.urls import reverse_lazy
from django.utils.translation import gettext as _
from django.views.generic import CreateView, DetailView, UpdateView
from django_filters.views import FilterView

from poradnia.utils.view_mixins import (
    FormValidMessageMixin,
    SelectRelatedMixin,
    UserFormKwargsMixin,
)

from .models import Feedback
from .utils import get_filter, get_form


class FeedbackListView(
    LoginRequiredMixin, PermissionRequiredMixin, SelectRelatedMixin, FilterView
):
    permission_required = "tasty_feedback.view_feedback"
    filterset_class = get_filter()
    select_related = ["user"]
    paginate_by = 25
    ordering = ["-pk"]
    model = Feedback


class FeedbackCreateView(
    LoginRequiredMixin, UserFormKwargsMixin, FormValidMessageMixin, CreateView
):
    model = Feedback
    form_class = get_form()

    def get_form_valid_message(self):
        return _("Feedback saved.")

    def get_success_url(self):
        referer_url = self.request.headers.get("referer", None)
        if referer_url:
            return referer_url
        else:
            return reverse("home")


class FeedbackDetailView(LoginRequiredMixin, PermissionRequiredMixin, DetailView):
    permission_required = "tasty_feedback.view_feedback"
    model = Feedback


# UpdateView without fields shows only the confirmation. It must not be a DeleteView,
# which would delete the feedback.
class FeedbackStatusView(LoginRequiredMixin, PermissionRequiredMixin, UpdateView):
    permission_required = "tasty_feedback.change_feedback"
    model = Feedback
    fields = []
    template_name_suffix = "_switch_status"
    success_url = reverse_lazy("tasty_feedback:list")

    def get_success_message(self):
        return _("%s updated") % (self.object)

    def form_valid(self, form):
        self.object.status = not self.object.status
        self.object.save()
        messages.success(self.request, self.get_success_message())
        return HttpResponseRedirect(self.get_success_url())
