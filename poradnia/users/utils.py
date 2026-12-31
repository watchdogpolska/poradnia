from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.views.generic import View


class PermissionMixin(LoginRequiredMixin, View):
    def get_queryset(self, *args, **kwargs):
        qs = super().get_queryset(*args, **kwargs)
        return qs.for_user(self.request.user)


class SuperuserPermissionMixin(PermissionMixin):
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


def user_display(user):
    """Name allauth shows in its pages, messages and e-mails."""
    return user.get_nicename()
