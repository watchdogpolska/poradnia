from __future__ import annotations

from django.contrib import messages
from django.utils.translation import gettext as _

from poradnia.template_mail.delivery import RequestMail, _request_mail_var

from .ui_mode import UI_MODE_COOKIE_NAME, _ui_mode_var, resolve_ui_mode


def is_account_settings_view(name):
    return name.startswith("mfa_") or name in {
        "account_email",
        "account_change_password",
        "account_reset_password",
        "account_reset_password_done",
        "account_reset_password_from_key",
        "account_reset_password_from_key_done",
        "account_set_password",
        "account_reauthenticate",
        "account_request_reauthentication_code",
        "account_confirm_reauthentication_code",
    }


# Not pages of the desktop version: the accessibility mode switch redirects back
# to the page it was used on, and Google sign-in may continue to an MFA page.
LAYOUT_NEUTRAL_VIEWS = {"ui_mode_switch", "google_login", "google_callback"}


class MobileAccountLayoutMiddleware:
    """Keep the layout choice through allauth's own POSTs and redirects.

    Account pages share their URLs between both versions, so the choice lives in
    the session. Opening any other page of the desktop version ends it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        match = request.resolver_match
        name = match.view_name
        if name in {"mobile:account_login", "mobile:signup"}:
            if not request.session.get("mobile_account_layout"):
                request.session["mobile_account_layout"] = True
        elif is_account_settings_view(name) or name == "account_login":
            layout = request.GET.get("widok")
            if layout == "mobile":
                request.session["mobile_account_layout"] = True
            elif layout == "desktop":
                request.session.pop("mobile_account_layout", None)
            request.mobile_account_page = request.session.get(
                "mobile_account_layout", False
            )
        elif (
            match.url_name  # unnamed routes serve files (media, favicon), not pages
            and match.namespace != "mobile"
            and name not in LAYOUT_NEUTRAL_VIEWS
            # Background requests of a desktop page open in another tab.
            and request.headers.get("Sec-Fetch-Mode", "navigate") == "navigate"
        ):
            request.session.pop("mobile_account_layout", None)


class UiModeMiddleware:
    """Resolve the ``ui_mode`` cookie into ``request.ui_mode`` and into the
    ``ui_mode`` ContextVar (see ``poradnia.utils.ui_mode.get_ui_mode``), for
    the handful of code paths that render HTML without a request object.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        mode = resolve_ui_mode(request.COOKIES.get(UI_MODE_COOKIE_NAME))
        request.ui_mode = mode
        token = _ui_mode_var.set(mode)
        try:
            return self.get_response(request)
        finally:
            _ui_mode_var.reset(token)


class FailedMailMiddleware:
    """Tell the person who made the request that mail to them was not sent.

    The transaction of the request is saved, and its mail sent, before the
    response gets here. Mail to anyone else is only logged: the client can do
    nothing about it and should not learn who gets it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        state = RequestMail()
        token = _request_mail_var.set(state)
        try:
            response = self.get_response(request)
        finally:
            _request_mail_var.reset(token)
        if state.failed:
            if request.user.is_authenticated:
                state.requester.add(request.user.email.lower())
            if state.requester_missed_mail:
                messages.warning(
                    request,
                    _("We could not send you an e-mail. Your data has been saved."),
                )
        return response
