from __future__ import annotations

import contextvars
from dataclasses import dataclass, field


@dataclass
class RequestMail:
    """Whose request it is, and whom its mail did not reach."""

    requester: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)

    @property
    def requester_missed_mail(self) -> bool:
        return bool(self.requester & self.failed)


# Set by FailedMailMiddleware for every request. Celery tasks and commands have
# no page to show a message on and keep the default.
_request_mail_var: contextvars.ContextVar[RequestMail | None] = contextvars.ContextVar(
    "request_mail", default=None
)


def set_requester_email(email: str) -> None:
    """Name the address of a person who is not logged in.

    Not for a form that must not reveal whether an account exists, unless it
    sends mail in either case.
    """
    if state := _request_mail_var.get():
        state.requester.add(email.lower())


def record_failed_mail(recipients: list[str]) -> None:
    if state := _request_mail_var.get():
        state.failed.update(email.lower() for email in recipients)
