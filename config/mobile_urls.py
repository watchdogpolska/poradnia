from allauth.account.views import (
    ConfirmEmailView,
    PasswordResetFromKeyView,
    PasswordResetView,
)
from django.urls import path, re_path, reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView

from poradnia.cases.views import MobileCaseDetailView, MobileCaseListView
from poradnia.cases.views.mobile_export import MobileCaseExportView
from poradnia.judgements.mobile_views import MobileCourtCaseCreateView
from poradnia.letters.forms import MobileNewCaseForm
from poradnia.letters.views import LetterCreateView, NewCaseCreateView
from poradnia.letters.views.cbv import MobileAttachmentPreviewView
from poradnia.users.mobile_views import (
    MobileLoginView,
    MobileProfileView,
    MobileSignupView,
    mobile_avatar,
)
from poradnia.users.views import AccountActivationResendView, AccountActivationView

app_name = "mobile"
mobile_context = {"mobile_ui": True}
mobile_login = reverse_lazy("mobile:account_login")
mobile_cases = reverse_lazy("mobile:cases")


def account_context(title, *, intro="", button="", flow=""):
    return {
        **mobile_context,
        "page_title": title,
        "page_intro": intro,
        "submit_label": button,
        "account_flow": flow,
    }


def notice_view(title, intro):
    return TemplateView.as_view(
        template_name="mobile/notice.html",
        extra_context=account_context(title, intro=intro),
    )


urlpatterns = [
    path(
        "strony/regulamin-poradnictwa/",
        TemplateView.as_view(
            template_name="pages/terms.html",
            extra_context={"document_layout": "mobile/document_shell.html"},
        ),
        name="terms",
    ),
    path(
        "strony/polityka-prywatnosci/",
        TemplateView.as_view(
            template_name="pages/privacy.html",
            extra_context={"document_layout": "mobile/document_shell.html"},
        ),
        name="privacy",
    ),
    path(
        "strony/deklaracja-dostepnosci/",
        TemplateView.as_view(
            template_name="pages/accessibility_statement.html",
            extra_context={"document_layout": "mobile/document_shell.html"},
        ),
        name="accessibility_statement",
    ),
    path(
        "zalaczniki/<int:pk>/podglad/",
        MobileAttachmentPreviewView.as_view(login_url=mobile_login),
        name="attachment_preview",
    ),
    path(
        "zalaczniki/<int:pk>/podglad/plik/",
        MobileAttachmentPreviewView.as_view(login_url=mobile_login, inline=True),
        name="attachment_preview_file",
    ),
    path(
        "",
        TemplateView.as_view(
            template_name="mobile/home.html", extra_context=mobile_context
        ),
        name="home",
    ),
    path(
        "nowa-sprawa/",
        NewCaseCreateView.as_view(
            form_class=MobileNewCaseForm,
            mobile_ui=True,
            extra_context=mobile_context,
            template_name="mobile/new_case.html",
        ),
        name="new_case",
    ),
    path(
        "wyslano/",
        notice_view(
            _("Check your inbox"),
            _(
                "We will email you instructions on what to do next. "
                "If the message has not arrived, check your spam folder."
            ),
        ),
        name="submitted",
    ),
    path(
        "logowanie/",
        MobileLoginView.as_view(
            template_name="mobile/account.html",
            success_url=mobile_cases,
            extra_context=account_context(
                _("Sign in to Poradnia"), button=_("Sign in to Poradnia"), flow="login"
            ),
        ),
        name="account_login",
    ),
    path(
        "rejestracja/",
        MobileSignupView.as_view(
            template_name="mobile/account.html",
            success_url=mobile_cases,
            extra_context=account_context(
                _("Create a Poradnia account"),
                button=_("Create a Poradnia account"),
                flow="signup",
            ),
        ),
        name="signup",
    ),
    path(
        "rejestracja/wyslano/",
        notice_view(
            _("Check your inbox"),
            _("Open the message from Poradnia and confirm your email address."),
        ),
        name="signup_sent",
    ),
    path(
        "rejestracja/potwierdz/<key>/",
        ConfirmEmailView.as_view(
            template_name="mobile/account.html",
            extra_context=account_context(
                _("Confirm your email address"),
                button=_("Confirm address"),
                flow="confirm",
            ),
        ),
        name="confirm_email",
    ),
    path(
        "haslo/",
        PasswordResetView.as_view(
            template_name="mobile/account.html",
            success_url=reverse_lazy("mobile:account_reset_password_done"),
            extra_context=account_context(
                _("Recover your password"),
                intro=_("Enter the email address linked to your account."),
                button=_("Send password reset link"),
            ),
        ),
        name="account_reset_password",
    ),
    path(
        "haslo/wyslano/",
        notice_view(
            _("Check your inbox"),
            _(
                "If an account is linked to this address, "
                "you will receive a password reset link."
            ),
        ),
        name="account_reset_password_done",
    ),
    re_path(
        r"^haslo/(?P<uidb36>[0-9A-Za-z]+)-(?P<key>[^/]+)/$",
        PasswordResetFromKeyView.as_view(
            template_name="mobile/account.html",
            success_url=reverse_lazy("mobile:account_reset_password_from_key_done"),
            extra_context=account_context(
                _("Set a new password"), button=_("Save new password"), flow="reset"
            ),
        ),
        name="account_reset_password_from_key",
    ),
    path(
        "haslo/zmienione/",
        notice_view(
            _("Your password has been changed"),
            _("You can sign in with your new password."),
        ),
        name="account_reset_password_from_key_done",
    ),
    path(
        "aktywuj/<uidb64>/wyslij-ponownie/",
        AccountActivationResendView.as_view(
            template_name="mobile/account.html",
            mobile_activation=True,
            success_url=mobile_login,
            extra_context=account_context(
                _("New activation link"), button=_("Send activation link")
            ),
        ),
        name="activate-resend",
    ),
    path(
        "aktywuj/<uidb64>/<token>/",
        AccountActivationView.as_view(
            template_name="mobile/account.html",
            success_url=mobile_cases,
            extra_context=account_context(
                _("Activate your account"),
                intro=_("Set a password to view your case and read the reply."),
                button=_("Activate your account"),
                flow="activate",
            ),
        ),
        name="activate",
    ),
    path(
        "sprawy/",
        MobileCaseListView.as_view(
            template_name="mobile/cases.html",
            login_url=mobile_login,
            extra_context=mobile_context,
        ),
        name="cases",
    ),
    path(
        "profil/",
        MobileProfileView.as_view(login_url=mobile_login, extra_context=mobile_context),
        name="profile",
    ),
    path("profil/awatar/<int:user_pk>/", mobile_avatar, name="profile_avatar"),
    path(
        "sprawy/sprawa-<int:case_pk>/awatar/<int:user_pk>/",
        mobile_avatar,
        name="case_avatar",
    ),
    path(
        "sprawy/sprawa-<int:pk>/",
        MobileCaseDetailView.as_view(login_url=mobile_login),
        name="case",
    ),
    path(
        "sprawy/sprawa-<int:case_pk>/odpowiedz/",
        LetterCreateView.as_view(
            mobile_ui=True,
            login_url=mobile_login,
            extra_context=mobile_context,
            template_name="mobile/reply.html",
        ),
        name="reply",
    ),
    path(
        "sprawy/sprawa-<int:pk>/eksport/md/",
        MobileCaseExportView.as_view(login_url=mobile_login),
        name="case_export",
    ),
    path(
        "sprawy/sprawa-<int:pk>/eksport/md/tekst/",
        MobileCaseExportView.as_view(preview=True, login_url=mobile_login),
        name="case_export_text",
    ),
    path(
        "sprawy/sprawa-<int:case_pk>/sygnatura/",
        MobileCourtCaseCreateView.as_view(
            login_url=mobile_login,
            extra_context=mobile_context,
        ),
        name="add_signature",
    ),
]
