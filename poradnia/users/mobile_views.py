from os.path import basename

from allauth.account import app_settings as account_settings
from allauth.account.views import EmailView, LoginView, SignupView
from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.messages.views import SuccessMessageMixin
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext_lazy as _
from sorl.thumbnail import get_thumbnail

from poradnia.records.models import Record
from poradnia.users.views import UserUpdateView


class AccountEmailView(EmailView):
    def get_template_names(self):
        if (
            getattr(self.request, "mobile_account_page", False)
            and not account_settings.CHANGE_EMAIL
        ):
            return ["mobile/email_manage.html"]
        return super().get_template_names()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if not getattr(self.request, "mobile_account_page", False):
            return context
        addresses = context["emailaddresses"]
        has_verified = any(address.verified for address in addresses)
        context["email_entries"] = [
            {
                "address": address,
                "can_make_primary": not address.primary
                and (address.verified or not has_verified),
                "can_remove": not address.primary and len(addresses) > 1,
            }
            for address in addresses
        ]
        context["verification_by_code"] = (
            account_settings.EMAIL_VERIFICATION_BY_CODE_ENABLED
        )
        return context

    def post(self, request, *args, **kwargs):
        if not getattr(request, "mobile_account_page", False) or not {
            "action_remove",
            "action_primary",
        }.intersection(request.POST):
            return super().post(request, *args, **kwargs)

        # Serialize removals and primary-address changes for this account.
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            return super().post(request, *args, **kwargs)


@login_required(login_url=reverse_lazy("mobile:account_login"))
def mobile_avatar(request, user_pk, case_pk=None):
    if user_pk == request.user.pk:
        user = request.user
    elif (
        case_pk
        and Record.objects.for_user(request.user)
        .filter(case_id=case_pk, letter__created_by_id=user_pk)
        .exists()
    ):
        user = get_object_or_404(get_user_model(), pk=user_pk)
    else:
        raise Http404
    if not user.picture:
        raise Http404
    avatar = get_thumbnail(user.picture, "96x96", crop="center", format="JPEG")
    try:
        image = avatar.storage.open(avatar.name, "rb")
    except FileNotFoundError as error:
        raise Http404 from error
    response = FileResponse(image, content_type="image/jpeg")
    response["Cache-Control"] = "private, no-store"
    return response


class MobileProfileView(SuccessMessageMixin, UserUpdateView):
    template_name = "mobile/profile.html"
    success_message = _("Profile details saved.")

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields["picture"].widget = forms.FileInput(
            attrs={"class": "form-control", "accept": "image/*"}
        )
        return form

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.object.picture:
            context["avatar_filename"] = basename(self.object.picture.name)
        return context

    def post(self, request, *args, **kwargs):
        if request.POST.get("action") == "remove-avatar":
            user = self.get_object()
            user.picture = None
            user.save(update_fields=["picture"])
            return redirect(self.get_success_url())
        return super().post(request, *args, **kwargs)

    def get_success_url(self):
        return reverse("mobile:profile")


class MobileLoginView(LoginView):
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # The mobile template has its own reset link that keeps the mobile layout.
        form.fields["password"].help_text = ""
        return form


class MobileSignupView(SignupView):
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if not settings.TURNSTILE_ENABLE:
            form.fields.pop("turnstile", None)
        return form

    def form_valid(self, form):
        response = super().form_valid(form)
        if response.headers.get("Location") == reverse(
            "account_email_verification_sent"
        ):
            return redirect("mobile:signup_sent")
        return response
