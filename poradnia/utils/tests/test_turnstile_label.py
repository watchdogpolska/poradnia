from unittest.mock import patch

from allauth.account.forms import SignupForm
from crispy_forms.utils import render_crispy_form
from django.contrib.auth.models import AnonymousUser
from django.test import TestCase, override_settings

from poradnia.letters.forms import NewCaseForm
from poradnia.users.forms.account import AccountActivationResendForm


# The captcha package reads the setting once, when it is imported.
@patch("turnstile.widgets.ENABLE", True)
@override_settings(TURNSTILE_ENABLE=True)
class TurnstileLabelTestCase(TestCase):
    """The captcha widget carries its own text, so its field has no label.

    A blank label rendered a lone required-field asterisk above the widget, a
    <label for> pointing at a <div>, and a stray ": " before the captcha error
    in the error summary.
    """

    def assert_no_captcha_label(self, form):
        html = render_crispy_form(form)

        self.assertIn("cf-turnstile", html)
        self.assertNotIn(f'for="{form["turnstile"].id_for_label}"', html)

    def test_new_case_form(self):
        self.assert_no_captcha_label(NewCaseForm(user=AnonymousUser()))

    def test_signup_form(self):
        # allauth's form adds e-mail and username to ACCOUNT_SIGNUP_FORM_CLASS.
        self.assert_no_captcha_label(SignupForm())

    def test_activation_resend_form(self):
        self.assert_no_captcha_label(AccountActivationResendForm())
