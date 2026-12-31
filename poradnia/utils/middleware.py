from __future__ import annotations

from django.contrib import messages
from django.utils.translation import gettext as _

from poradnia.template_mail.delivery import RequestMail, _request_mail_var

from .ui_mode import UI_MODE_COOKIE_NAME, _ui_mode_var, resolve_ui_mode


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
