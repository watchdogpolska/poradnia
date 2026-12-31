from crispy_forms.bootstrap import PrependedText
from crispy_forms.layout import Layout, Submit
from django import forms
from django.contrib.auth import get_user_model
from django.utils.safestring import mark_safe
from django.utils.timezone import now
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from turnstile.fields import TurnstileField

from poradnia.users.newsletter import is_newsletter_enabled
from poradnia.utils.constants import TURNSTILE_ERROR_MESSAGES
from poradnia.utils.crispy_forms_helpers import (
    FormHorizontalMixin,
    GIODOMixin,
    SingleButtonMixin,
)

NEWSLETTER_LABEL = gettext_lazy(
    "I want to receive the newsletter of Sieć Obywatelska Watchdog Polska "
    "(optional). I can withdraw my consent at any time. Details are in the "
    '<a href="https://siecobywatelska.pl/polityka-prywatnosci">'
    "privacy policy</a>."
)


class SignupForm(
    FormHorizontalMixin,
    GIODOMixin,
    forms.ModelForm,
):

    turnstile = TurnstileField(
        label="", error_messages=TURNSTILE_ERROR_MESSAGES, language="pl"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if is_newsletter_enabled():
            self.fields["newsletter"] = forms.BooleanField(
                label=mark_safe(NEWSLETTER_LABEL), required=False
            )
        self.helper.label_class = "col-lg-3"
        self.helper.field_class = "col-lg-9"
        self.helper.layout = Layout(
            "first_name",
            "last_name",
            PrependedText("username", mark_safe('<i class="fas fa-user"></i>')),
            PrependedText("email", "@"),
            PrependedText(
                "password1", mark_safe('<i class="fas fa-key"></i>'), type="password"
            ),
            PrependedText(
                "password2", mark_safe('<i class="fas fa-key"></i>'), type="password"
            ),
            "giodo",
            *(["newsletter"] if is_newsletter_enabled() else []),
            "turnstile",
        )
        self.helper.add_input(Submit("signup", _("Signup"), css_class="btn-primary"))

    class Meta:
        model = get_user_model()  # use this function for swapping user model
        fields = ["first_name", "last_name"]

    def save(self, user):
        user.save()

    def signup(self, request, user):
        if self.cleaned_data.get("newsletter"):
            user.newsletter_consent_on = now()
            user.save(update_fields=["newsletter_consent_on"])


class AccountActivationResendForm(SingleButtonMixin, forms.Form):
    action_text = _("Wyślij nowy link aktywacyjny")

    turnstile = TurnstileField(
        label="", error_messages=TURNSTILE_ERROR_MESSAGES, language="pl"
    )
