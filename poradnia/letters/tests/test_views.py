import hashlib
import json
import os
import zipfile
from io import BytesIO
from unittest.mock import MagicMock, patch

from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.messages import get_messages
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse, reverse_lazy
from guardian.shortcuts import assign_perm

from poradnia.cases.factories import CaseFactory, CaseUserObjectPermissionFactory
from poradnia.cases.models import Case
from poradnia.letters.factories import AttachmentFactory, LetterFactory
from poradnia.letters.models import Letter
from poradnia.letters.settings import LETTER_RECEIVE_SECRET
from poradnia.letters.views.cbv import (
    NEW_CASE_ANONYMOUS_TEXT,
    LetterAjaxDatatableView,
)
from poradnia.users.factories import StaffFactory, UserFactory
from poradnia.users.templatetags.users_tags import get_avatar_url
from poradnia.utils.tests.mixins import AssertSendMailMixin

from .compat import refresh_from_db


class CaseMixin(AssertSendMailMixin):
    def _add_random_user(self, case, **kwargs):
        user = UserFactory(**kwargs)
        assign_perm("can_view", user, case)
        return user


class NewCaseMixin(CaseMixin):
    url = reverse_lazy("letters:add")
    template_name = "letters/form_new.html"
    fields = None

    def post(self, data=None):
        return self.client.post(self.url, data=data or self.get_data())

    def get_case(self):
        return Case.objects.filter(name="Lorem ipsum subject example")

    def get_letter(self):
        return Letter.objects.filter(name="Lorem ipsum subject example")

    def test_template_used(self, mock: MagicMock):
        resp = self.client.get(self.url)
        self.assertTemplateUsed(resp, self.template_name)

    def test_field_map(self, mock: MagicMock):
        resp = self.client.get(self.url)
        self.assertEqual(list(resp.context_data["form"].fields.keys()), self.fields)

    def test_new_case_enqueues_new_case_pipeline(self, mock: MagicMock):
        with (
            patch("poradnia.cases.tasks.process_new_case_pipeline_task.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.post()
        letter = self.get_letter().get()
        delay.assert_called_once_with(letter.case_id, letter.pk)


@patch("turnstile.fields.TurnstileField.validate", return_value=True)
class NewCaseAnonymousTestCase(NewCaseMixin, TestCase):
    fields = ["name", "text", "email_registration", "turnstile", "giodo"]
    post_data = {
        "newcase-email_registration": "my_email@oh-noes.pl",
        "newcase-giodo": "on",
        "newcase-name": "Lorem ipsum subject example",
        "newcase-text": "Lorem ipsum example text",
        "turnstile": "valid-turnstile-response",  # Mocked valid Turnstile response
    }

    def get_data(self):
        return self.post_data

    def test_user_registration(self, mock: MagicMock):
        """A brand-new anonymous submitter gets only a neutral activation
        e-mail - no password, no case content - until they prove mailbox
        ownership by activating."""
        self.post()
        self.assertMailSend(
            template="users/email/account_activation.txt",
            subject="Aktywacja konta w Poradni Sieci Obywatelskiej - Watchdog Polska",
        )

    def test_user_notification_withheld_until_activated(self, mock: MagicMock):
        self.post()
        self.assertMailSend(
            template="cases/email/case_registered.txt", expected_count=0
        )

    def test_case_exists(self, mock: MagicMock):
        self.post()
        self.assertEqual(self.get_case().count(), 1)

    def test_letter_exists(self, mock: MagicMock):
        self.post()
        self.assertEqual(self.get_letter().count(), 1)

    def test_letter_use_correct_case(self, mock: MagicMock):
        self.post()
        self.assertEqual(self.get_letter().get().case, self.get_case().get())

    def test_object_test(self, mock: MagicMock):
        self.post()
        obj = self.get_letter().get()
        self.assertEqual("Lorem ipsum subject example", obj.name)
        self.assertEqual("Lorem ipsum example text", obj.text)
        self.assertEqual(obj.case.client, obj.created_by)
        self.assertEqual(obj.case.client.email, "my_email@oh-noes.pl")

    def test_new_case_redirects_to_generic_page(self, mock: MagicMock):
        """The response for a brand-new e-mail must look identical to the
        one for an already-registered e-mail (see the test below) - both
        redirect anonymous submitters to the generic homepage, never to the
        case they can't view anyway."""
        resp = self.post()
        self.assertRedirects(resp, reverse("home"))

    def test_existing_account_does_not_disclose_account_or_create_case(
        self, mock: MagicMock
    ):
        UserFactory(email=self.post_data["newcase-email_registration"])
        with (
            patch("poradnia.cases.tasks.process_new_case_pipeline_task.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            resp = self.post()
        delay.assert_not_called()
        self.assertRedirects(resp, reverse("home"))
        self.assertEqual(self.get_case().count(), 0)
        self.assertEqual(self.get_letter().count(), 0)
        self.assertMailSend(
            template="users/email/existing_case_attempt.txt",
            to=self.post_data["newcase-email_registration"],
        )


@patch("turnstile.fields.TurnstileField.validate", return_value=True)
class AdminNewCaseTestCase(NewCaseMixin, TestCase):
    fields = ["name", "text", "client", "email", "turnstile", "giodo"]

    def get_data(self):
        self.email = UserFactory.build().email
        return {
            "newcase-client-autocomplete": "",
            "newcase-email": self.email,
            "newcase-giodo": "on",
            "newcase-name": "Lorem ipsum subject example",
            "newcase-text": "Lorem ipsum example text",
            "turnstile": "valid-turnstile-response",
        }

    def setUp(self):
        self.user = UserFactory(is_staff=True, is_superuser=True)
        self.client.login(username=self.user.username, password="pass")

    def test_user_registration(self, mock: MagicMock):
        self.post()
        self.assertMailSend(
            template="users/email/account_activation.txt", to=self.email
        )

    def test_user_notification_withheld_until_activated(self, mock: MagicMock):
        self.post()
        self.assertMailSend(
            template="cases/email/case_registered.txt",
            to=self.email,
            expected_count=0,
        )


@patch("turnstile.fields.TurnstileField.validate", return_value=True)
class UserNewCaseTestCase(NewCaseMixin, TestCase):
    fields = ["name", "text", "turnstile"]

    def get_data(self):
        return {
            "newcase-name": "Lorem ipsum subject example",
            "newcase-text": "Lorem ipsum example text",
            "turnstile": "valid-turnstile-response",  # Mocked valid Turnstile response
        }

    def setUp(self):
        self.user = UserFactory()
        # allauth lets only verified addresses log in (mandatory verification).
        EmailAddress.objects.create(
            user=self.user, email=self.user.email, verified=True, primary=True
        )
        self.client.login(username=self.user.username, password="pass")

    def test_user_self_notify(self, mock: MagicMock):
        self.post()
        self.assertMailSend(
            template="cases/email/case_registered.txt",
            subject="Sprawa Lorem ipsum subject example zarejestrowana w systemie",
            to=self.user.email,
        )


@patch("turnstile.fields.TurnstileField.validate", return_value=True)
class GoogleUserNewCaseTestCase(NewCaseMixin, TestCase):
    """An account from Google sign-in has no password, but a verified address."""

    fields = ["name", "text", "turnstile"]

    def get_data(self):
        return {
            "newcase-name": "Lorem ipsum subject example",
            "newcase-text": "Lorem ipsum example text",
            "turnstile": "valid-turnstile-response",
        }

    def setUp(self):
        self.user = UserFactory()
        self.user.set_unusable_password()
        self.user.save()
        EmailAddress.objects.create(
            user=self.user, email=self.user.email, verified=True, primary=True
        )
        self.client.force_login(self.user)

    def test_user_self_notify(self, mock: MagicMock):
        self.post()
        self.assertMailSend(
            template="cases/email/case_registered.txt",
            subject="Sprawa Lorem ipsum subject example zarejestrowana w systemie",
            to=self.user.email,
        )


class AddLetterTestCase(CaseMixin, TestCase):
    post_data = {
        "name": "Odp:  Pytanie o dostep do informacji publicznej",
        "status": "done",
        "text": "*bold* **italic** [link](http://google.pl)",
    }

    def setUp(self):
        self.case = CaseFactory(handled=False)
        self.url = reverse("letters:add", kwargs={"case_pk": self.case.pk})

    def post(self, data=None):
        params = self.post_data.copy()
        params.update(data or {})
        self.client.login(username=self.user.username, password="pass")
        assign_perm("can_add_record", self.user, self.case)
        return self.client.post(self.url, data=params)

    def resp_user(self, staff, can_send_to_client, **kwargs):
        self.user = UserFactory(is_staff=staff)
        if can_send_to_client:
            assign_perm("can_send_to_client", self.user, self.case)
        return self.post(data=kwargs)

    def _test_status_field(self, staff, can_send_to_client, expected, **kwargs):
        self.resp_user(can_send_to_client=can_send_to_client, staff=staff, **kwargs)
        self.assertEqual(Letter.objects.get().status, expected)

    def test_status_field_staff_can_send_to_client_false(self):
        self._test_status_field(
            staff=True, can_send_to_client=False, expected=Letter.STATUS.staff
        )

    def test_status_field_user_true(self):
        self._test_status_field(
            staff=False, can_send_to_client=True, expected=Letter.STATUS.done
        )

    def test_status_field_user_false(self):
        self._test_status_field(
            staff=False, can_send_to_client=False, expected=Letter.STATUS.done
        )

    def test_status_field_staff_can_send(self):
        self._test_status_field(
            staff=True, can_send_to_client=True, expected=Letter.STATUS.done, send="X"
        )

    def test_status_field_staff_can_send_staff(self):
        self._test_status_field(
            staff=True,
            can_send_to_client=True,
            expected=Letter.STATUS.staff,
            send_staff="X",
        )

    def test_status_field_staff_project(self):
        self._test_status_field(
            staff=True,
            can_send_to_client=True,
            expected=Letter.STATUS.staff,
            project="X",
        )

    def test_client_letter_reopens_closed_case_without_team_as_free(self):
        Case.objects.filter(pk=self.case.pk).update(status=Case.STATUS.closed)
        self.resp_user(staff=False, can_send_to_client=False)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.free)

    def test_client_letter_reopens_closed_case_with_team_as_moderated(self):
        assign_perm("can_view", UserFactory(is_staff=True), self.case)
        Case.objects.filter(pk=self.case.pk).update(status=Case.STATUS.closed)
        self.resp_user(staff=False, can_send_to_client=False)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.moderated)

    def test_client_letter_reopens_closed_case_keeping_assignee(self):
        assign_perm("can_send_to_client", UserFactory(is_staff=True), self.case)
        Case.objects.filter(pk=self.case.pk).update(status=Case.STATUS.closed)
        self.resp_user(staff=False, can_send_to_client=False)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.assigned)

    def _test_email(self, func, status, user_notify, staff_notify=True):
        user_user = self._add_random_user(self.case, is_staff=False)
        user_staff = self._add_random_user(self.case, is_staff=True)
        func()
        self.assertEqual(Letter.objects.get().status, status)
        template = "letters/email/letter_created.txt"
        self.assertMailSend(
            template=template,
            to=user_user.email,
            expected_count=1 if user_notify else 0,
        )
        self.assertMailSend(
            template=template,
            to=user_staff.email,
            expected_count=1 if staff_notify else 0,
        )
        if settings.RICH_TEXT_ENABLED:
            self.assertIn(
                '<p><em>bold</em> <strong>italic</strong> <a href="http://google.pl">link</a></p>',
                mail.outbox[0].body,
            )
        letter = Letter.objects.get()
        self.assertIn(letter.name, mail.outbox[0].subject)
        self.assertIn(str(self.user), mail.outbox[0].subject)

    def test_email_make_done(self):
        self._test_email(
            self.test_status_field_staff_can_send,
            status=Letter.STATUS.done,
            user_notify=True,
            staff_notify=True,
        )

    def test_email_make_staff(self):
        self._test_email(
            self.test_status_field_staff_can_send_staff,
            status=Letter.STATUS.staff,
            user_notify=False,
            staff_notify=True,
        )

    def test_notify_user_with_notify_unassigned_letter(self):
        management_user = UserFactory(notify_unassigned_letter=True)

        self.user = UserFactory(is_staff=True)
        assign_perm("can_add_record", self.user, self.case)
        self.client.login(username=self.user.username, password="pass")

        data = self.post_data.copy()
        data["project"] = "True"

        self.client.post(self.url, data=data)
        self.assertMailSend(to=management_user.email)

    def test_notify_management_if_not_lawyer(self):
        management_user = UserFactory(notify_unassigned_letter=True)

        self.user = UserFactory(is_staff=False)
        assign_perm("can_add_record", self.user, self.case)
        self.client.login(username=self.user.username, password="pass")

        data = self.post_data.copy()

        self.client.post(self.url, data=data)

        self.assertMailSend(to=management_user.email)

        self.user = UserFactory(is_staff=True)
        assign_perm("can_send_to_client", self.user, self.case)

        self.client.post(self.url, data=data)

    def test_not_notify_management_if_has_lawyer(self):
        management_user = UserFactory(notify_unassigned_letter=True)

        self.user = UserFactory(is_staff=False)
        assign_perm("can_add_record", self.user, self.case)
        assign_perm("can_send_to_client", UserFactory(is_staff=True), self.case)
        self.client.login(username=self.user.username, password="pass")

        data = self.post_data.copy()

        self.client.post(self.url, data=data)

        self.assertMailSend(to=management_user.email, expected_count=0)


class ProjectAddLetterTestCase(CaseMixin, TestCase):
    post_data = {
        "name": "Odp:  Pytanie o dostep do informacji publicznej",
        "text": "XX",
    }

    def setUp(self):
        self.case = CaseFactory(has_project=False)
        self.url = reverse("letters:add", kwargs={"case_pk": self.case.pk})

    def post(self, data=None):
        params = self.post_data.copy()
        params.update(data or {})
        self.client.login(username=self.user.username, password="pass")
        assign_perm("can_add_record", self.user, self.case)
        return self.client.post(self.url, data=params)

    def resp_user(self, staff, can_send_to_client=False, **kwargs):
        self.user = UserFactory(is_staff=staff)
        if can_send_to_client:
            assign_perm("can_send_to_client", self.user, self.case)
        return self.post(data=kwargs)

    def test_save_non_staff(self):
        self.resp_user(staff=False, save="Yes")
        self.case = refresh_from_db(self.case)
        self.assertEqual(self.case.has_project, False)

    def test_project_voluntier(self):
        self.resp_user(staff=True, can_send_to_client=True, project="Hell yeah!")
        self.case = refresh_from_db(self.case)
        self.assertEqual(self.case.has_project, True)


class SendLetterTestCase(CaseMixin, TestCase):
    note_text = "Lorem ipsum XYZ123"

    def assertEmailReceived(self, email, template=None):
        emails = [
            x.to[0]
            for x in mail.outbox
            if not template or template in self._templates_used(x)
        ]
        self.assertIn(email, emails)

    def assertEmailNotReceived(self, email, template=None):
        emails = [
            x.to[0]
            for x in mail.outbox
            if not template or template in self._templates_used(x)
        ]
        self.assertNotIn(email, emails)

    def setUp(self):
        self.object = LetterFactory(status=Letter.STATUS.staff)
        self.url = reverse("letters:send", kwargs={"pk": self.object.pk})
        self.user = UserFactory(is_staff=True, is_superuser=True)
        self.client.login(username=self.user.username, password="pass")

    def test_provide_form(self):
        resp = self.client.get(self.url)
        self.assertContains(resp, self.object)
        self.assertIn("form", resp.context)

    def _test_send(self):
        resp = self.client.post(self.url, data={"comment": self.note_text})
        return resp

    def test_create_a_note(self):
        self._test_send()
        new = Letter.objects.last()
        self.assertNotEqual(new, self.object)
        self.assertEqual(new.status, Letter.STATUS.staff)
        self.assertEqual(new.text, self.note_text)

    def test_notify_staff_about_note(self):
        user1 = self._add_random_user(is_staff=True, case=self.object.case)
        user2 = self._add_random_user(is_staff=False, case=self.object.case)
        assign_perm("can_send_to_client", user1, self.object.case)
        self._test_send()

        template = "letters/email/letter_drop_a_note.txt"
        self.assertMailSend(template=template, to=user1.email)
        self.assertMailSend(template=template, to=user2.email, expected_count=0)

    def test_notify_user_about_acceptation(self):
        user1 = self._add_random_user(is_staff=True, case=self.object.case)
        user2 = self._add_random_user(is_staff=False, case=self.object.case)

        self._test_send()

        template = "letters/email/letter_send_to_client.txt"
        self.assertMailSend(template=template, to=user1.email)
        self.assertMailSend(template=template, to=user2.email)
        self.assertMailSend(to=user2.email)  # avoid double message

    def test_accepted_letter_contains_attachment(self):
        letter = AttachmentFactory(letter=self.object)

        self._test_send()

        self.assertIn(letter.get_full_url(), mail.outbox[0].body)

    def test_update_project(self):
        self.object.case.has_project = True
        self.object.case.save()
        self._test_send()
        self.object.case = refresh_from_db(self.object.case)
        self.assertEqual(self.object.case.has_project, False)

    def test_notify_management_to_internal_if_not_lawyer(self):
        user1 = UserFactory(notify_unassigned_letter=True, is_staff=True)
        user2 = self._add_random_user(is_staff=True, case=self.object.case)
        user3 = self._add_random_user(is_staff=True, case=self.object.case)

        self._test_send()
        template = "letters/email/letter_drop_a_note.txt"
        self.assertMailSend(template=template, expected_count=3)
        self.assertMailSend(template=template, to=user1.email)
        self.assertMailSend(template=template, to=user2.email)
        self.assertMailSend(template=template, to=user3.email)

    def test_not_notify_management_to_internal_if_lawyer_assigned(self):
        user1 = UserFactory(notify_unassigned_letter=True, is_staff=True)
        user2 = self._add_random_user(is_staff=True, case=self.object.case)
        user3 = self._add_random_user(is_staff=True, case=self.object.case)
        assign_perm("can_send_to_client", user2, self.object.case)

        self._test_send()

        template = "letters/email/letter_drop_a_note.txt"
        self.assertMailSend(template=template, expected_count=2)
        self.assertMailSend(template=template, to=user1.email, expected_count=0)
        self.assertMailSend(template=template, to=user2.email)
        self.assertMailSend(template=template, to=user3.email)


class StreamAttachmentViewTestCase(TestCase):
    def setUp(self):
        self.attachment = AttachmentFactory()
        self.url = reverse(
            "letters:attachments_zip",
            kwargs={
                "case_pk": self.attachment.letter.case_id,
                "letter_pk": self.attachment.letter.pk,
            },
        )
        self.user = UserFactory(is_staff=True, is_superuser=True)
        self.client.login(username=self.user.username, password="pass")

    def test_streaming_of_file(self):
        resp = self.client.get(self.url)
        # self.assertContains(resp, self.attacment)
        # self.assertIn('form', resp.context)
        output = BytesIO()
        for chunk in resp.streaming_content:
            output.write(chunk)
        with zipfile.ZipFile(output) as myzip:
            filename = myzip.filelist[0].orig_filename
            self.assertEqual(self.attachment.filename, filename)
            with myzip.open(filename) as myfile:
                archived_file_md5 = self._hash_of_file(myfile)
                original_file_md5 = self._hash_of_file(self.attachment.attachment.file)
                self.assertEqual(archived_file_md5, original_file_md5)

    def _hash_of_file(self, myfile):
        hash_md5 = hashlib.md5()
        for chunk in iter(lambda: myfile.read(4096), b""):
            hash_md5.update(chunk)
        return hash_md5.hexdigest()


class AttachmentTextContentModalViewTestCase(TestCase):
    def setUp(self):
        self.attachment = AttachmentFactory(
            letter__status=Letter.STATUS.done, text_content="secret-text"
        )
        self.case = self.attachment.letter.case
        self.url = reverse(
            "letters:attachment_text_content_modal", kwargs={"pk": self.attachment.pk}
        )

    def _login(self, user):
        self.client.login(username=user.username, password="pass")

    def test_user_with_case_access_sees_text(self):
        user = UserFactory()
        assign_perm("cases.can_view", user, self.case)
        self._login(user)
        self.assertContains(self.client.get(self.url), "secret-text")

    def test_user_without_case_access_gets_404(self):
        self._login(UserFactory())
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 404)
        self.assertNotContains(resp, "secret-text", status_code=404)

    def test_staff_without_case_access_gets_404(self):
        self._login(UserFactory(is_staff=True))
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_client_cannot_read_staff_only_letter_attachment(self):
        self.attachment.letter.status = Letter.STATUS.staff
        self.attachment.letter.save()
        user = UserFactory()
        assign_perm("cases.can_view", user, self.case)
        self._login(user)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)


class DownloadAttachmentViewTestCase(TestCase):
    def setUp(self):
        self.attachment = AttachmentFactory()
        self.url = self.attachment.get_absolute_url()
        self.user = UserFactory(is_staff=True, is_superuser=True)
        self.client.login(username=self.user.username, password="pass")

    def test_get_file_url(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)


class ReceiveEmailTestCase(TestCase):
    def get_eml_content(self):
        test_eml_file_path = os.path.join(os.path.dirname(__file__), "test.eml")
        with open(test_eml_file_path, "rb") as eml_file:
            eml_disk_content = eml_file.read()
        return eml_disk_content

    def setUp(self):
        self.url = reverse("letters:webhook")
        self.authenticated_url = f"{self.url}?secret={LETTER_RECEIVE_SECRET}"

    def test_required_authentication(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    @override_settings(LETTER_RECEIVE_ALLOWED_IPS=["203.0.113.1"])
    def test_refuse_request_from_disallowed_ip(self):
        response = self.client.post(path=self.authenticated_url, data=self._get_body())
        self.assertEqual(response.status_code, 403)

    @override_settings(LETTER_RECEIVE_ALLOWED_IPS=["203.0.113.1"])
    def test_accept_request_from_allowed_ip_via_x_real_ip(self):
        response = self.client.post(
            path=self.authenticated_url,
            data=self._get_body(),
            headers={"x-real-ip": "203.0.113.1"},
        )
        self.assertEqual(response.json()["status"], "OK")

    def test_sample_request(self):
        case = CaseFactory()
        data_body = self._get_body(case)
        response = self.client.post(path=self.authenticated_url, data=data_body)

        self.assertEqual(response.json()["status"], "OK")

        self.assertEqual(case.record_set.count(), 1)
        letter = case.record_set.all()[0].content_object

        self.assertEqual(
            letter.text, "W dniach 3.07-17.08.2018 r. przebywam na urlopie."
        )
        self.assertEqual(letter.attachment_set.all().count(), 1)

        eml_content = letter.eml.read().decode("utf-8")
        attachment_content = (
            letter.attachment_set.all()[0].attachment.read().decode("utf-8")
        )
        html_content = letter.html
        expected_html = (
            "<p>Hello,</p>\n<p>This is an example email with "
            "<b>HTML</b> content.</p>\n<p>Regards,<br>Sender</p>"
        )
        self.assertEqual(eml_content, self.get_eml_content().decode("utf-8"))
        self.assertEqual(html_content.strip(), expected_html)
        self.assertEqual(attachment_content, "my-content")

    def test_reopen_case_free(self):
        case = CaseFactory(status=Case.STATUS.closed, handled=True)
        response = self.client.post(
            path=self.authenticated_url, data=self._get_body(case)
        )
        self.assertEqual(response.json()["status"], "OK")
        self.assertEqual(Case.objects.get(pk=case.pk).status, Case.STATUS.free)
        self.assertEqual(Case.objects.get(pk=case.pk).handled, False)

    def test_reopen_case_assigned(self):
        case = CaseFactory(status=Case.STATUS.closed, handled=True)
        CaseUserObjectPermissionFactory(
            content_object=case,
            permission_name="can_send_to_client",
            user__is_staff=True,
        )
        response = self.client.post(
            path=self.authenticated_url, data=self._get_body(case)
        )
        self.assertEqual(response.json()["status"], "OK")
        self.assertEqual(Case.objects.get(pk=case.pk).status, Case.STATUS.assigned)
        self.assertEqual(Case.objects.get(pk=case.pk).handled, False)

    def test_no_valid_email(self):
        response = self.client.post(path=self.authenticated_url, data=self._get_body())
        letter = Letter.objects.first()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(letter.case.created_by.email, "new-user@example.com")

    @override_settings(NOTIFY_AUTHOR=True)
    def test_notify_staff_about_user_letter_with_notify_author_enabled(self):
        self._test_notify_staff_about_user_letter(expect_author_notification=True)

    @override_settings(NOTIFY_AUTHOR=False)
    def test_notify_staff_about_user_letter_with_notify_author_disabled(self):
        self._test_notify_staff_about_user_letter(expect_author_notification=False)

    def _test_notify_staff_about_user_letter(self, expect_author_notification):
        case = CaseFactory(client__is_staff=False)
        cuop_user = CaseUserObjectPermissionFactory(
            content_object=case,
            user__is_staff=True,
        )
        cuop_lawyer = CaseUserObjectPermissionFactory(
            content_object=case,
            permission_name="can_send_to_client",
            user__is_staff=True,
        )
        response = self.client.post(
            path=self.authenticated_url, data=self._get_body(case, case.client.email)
        )
        self.assertEqual(response.json()["status"], "OK")

        emails = [x.to[0] for x in mail.outbox]
        if expect_author_notification:
            self.assertEqual(len(emails), 3)
            self.assertIn(case.client.email, emails)  # notify self
        else:
            self.assertEqual(len(emails), 2)
            self.assertNotIn(case.client.email, emails)  # skip notify self
        self.assertIn(cuop_lawyer.user.email, emails)
        self.assertIn(cuop_user.user.email, emails)

    def test_user_permission_after_create(self):
        user = UserFactory()
        response = self.client.post(
            path=self.authenticated_url, data=self._get_body(from_=user.email)
        )
        self.assertEqual(response.json()["status"], "OK")
        case = Case.objects.get()
        self.assertTrue(
            case.get_users_with_perms().filter(pk=case.created_by.pk).exists()
        )

    def test_refuse_misaddressed_letter(self):
        user = UserFactory()
        response = self.client.post(
            path=self.authenticated_url,
            data=self._get_body(
                from_=user.email, headers={"to": ["some-other-mail@example.com"]}
            ),
        )
        self.assertEqual(response.status_code, 400)
        emails = [x.to[0] for x in mail.outbox]
        self.assertEqual(len(emails), 1)
        self.assertIn(user.email, emails)

    def test_reject_wrong_content_type(self):
        response = self.client.post(
            path=self.authenticated_url, data="{}", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Letter.objects.exists())

    def test_reject_missing_manifest(self):
        body = self._get_body()
        del body["manifest"]
        response = self.client.post(path=self.authenticated_url, data=body)
        self.assertContains(response, "Missing 'manifest'", status_code=400)
        self.assertFalse(Letter.objects.exists())

    def test_reject_missing_eml(self):
        body = self._get_body()
        del body["eml"]
        response = self.client.post(path=self.authenticated_url, data=body)
        self.assertContains(response, "Missing 'eml'", status_code=400)
        self.assertFalse(Letter.objects.exists())

    def test_refuse_misaddressed_autoreply_without_notifying(self):
        response = self.client.post(
            path=self.authenticated_url,
            data=self._get_body(
                headers={
                    "to": ["some-other-mail@example.com"],
                    "auto_reply_type": "vacation-reply",
                }
            ),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["reason"], "autoreply")
        self.assertFalse(response.json()["notified"])
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(Letter.objects.exists())

    def test_reject_missing_sender(self):
        response = self.client.post(
            path=self.authenticated_url, data=self._get_body(headers={"from": []})
        )
        self.assertContains(response, "Missing sender email address", status_code=400)
        self.assertFalse(Letter.objects.exists())

    def test_multiple_matching_cases_uses_existing_case(self):
        first, second = CaseFactory(), CaseFactory()
        cases_before = Case.objects.count()
        body = self._get_body(headers={"to+": [first.get_email(), second.get_email()]})
        response = self.client.post(path=self.authenticated_url, data=body)
        self.assertEqual(response.json()["status"], "OK")
        self.assertEqual(Case.objects.count(), cases_before)
        letter = Letter.objects.get(pk=response.json()["letter"])
        self.assertIn(letter.case_id, [first.pk, second.pk])

    def test_staff_sender_without_send_permission_creates_staff_letter(self):
        case = CaseFactory(handled=True)
        staff = UserFactory(is_staff=True)
        response = self.client.post(
            path=self.authenticated_url, data=self._get_body(case, from_=staff.email)
        )
        letter = Letter.objects.get(pk=response.json()["letter"])
        self.assertEqual(letter.status, Letter.STATUS.staff)
        self.assertFalse(Case.objects.get(pk=case.pk).handled)

    def test_staff_sender_with_send_permission_marks_case_handled(self):
        case = CaseFactory(handled=False)
        staff = UserFactory(is_staff=True)
        assign_perm("cases.can_send_to_client", staff, case)
        response = self.client.post(
            path=self.authenticated_url, data=self._get_body(case, from_=staff.email)
        )
        letter = Letter.objects.get(pk=response.json()["letter"])
        self.assertEqual(letter.status, Letter.STATUS.done)
        self.assertTrue(Case.objects.get(pk=case.pk).handled)

    @override_settings(SIMILAR_CASES_INDEX_ENABLED=False)
    def test_new_case_enqueues_new_case_pipeline(self):
        with (
            patch("poradnia.cases.tasks.process_new_case_pipeline_task.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(
                path=self.authenticated_url, data=self._get_body()
            )
        letter = Letter.objects.get(pk=response.json()["letter"])
        delay.assert_called_once_with(letter.case_id, letter.pk)

    @override_settings(SIMILAR_CASES_INDEX_ENABLED=False)
    def test_existing_case_enqueues_attachment_text_extraction(self):
        case = CaseFactory()
        with (
            patch(
                "poradnia.letters.tasks.update_letter_attachments_text_content_task.delay"
            ) as delay,
            patch(
                "poradnia.cases.tasks.process_new_case_pipeline_task.delay"
            ) as pipeline,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(
                path=self.authenticated_url, data=self._get_body(case)
            )
        delay.assert_called_once_with(response.json()["letter"])
        pipeline.assert_not_called()

    def _get_body(self, case=None, from_=None, headers=None):
        domain = settings.PORADNIA_EMAIL_DOMAIN
        manifest = {
            "headers": {
                "cc": [],
                "date": "2018-07-30T11:33:22",
                "from": [from_ or "new-user@example.com"],
                "message_id": "<E1fk6QU-00CPTw-Ey@s50.hekko.net.pl>",
                "subject": "Nowa wiadomość",
                "to": [case.get_email() if case else f"user-b@{domain}"],
                "to+": [
                    "user-b@siecobywatelska.pl",
                    "user-c@siecobywatelska.pl",
                    case.get_email() if case else f"user-b@{domain}",
                ],
                **(headers or {}),
            },
            "text": {
                "content": "W dniach 3.07-17.08.2018 r. przebywam na urlopie.",
                "quote": "",
            },
            "files_count": 1,
        }
        attachments = [SimpleUploadedFile("my-doc.bin", b"my-content")]

        eml = SimpleUploadedFile(
            "my-content.eml", self.get_eml_content(), content_type="message/rfc822"
        )
        return {
            "manifest": SimpleUploadedFile(
                "manifest.json", json.dumps(manifest).encode("utf-8")
            ),
            "eml": eml,
            "attachment": attachments,
        }


@override_settings(SIMILAR_CASES_INDEX_ENABLED=False)
@patch("poradnia.cases.tasks.process_new_case_pipeline_task.delay")
class CaseActivationEmailTestCase(AssertSendMailMixin, TestCase):
    """A new case from an unverified address gets an activation link in place
    of the case registered e-mail, once, and never twice in a row."""

    get_eml_content = ReceiveEmailTestCase.get_eml_content
    _get_body = ReceiveEmailTestCase._get_body
    activation = "users/email/account_activation.txt"
    registered = "cases/email/case_registered.txt"

    def setUp(self):
        cache.clear()  # rate limits
        self.url = f"{reverse('letters:webhook')}?secret={LETTER_RECEIVE_SECRET}"

    def receive(self, sender):
        response = self.client.post(self.url, data=self._get_body(from_=sender))
        self.assertEqual(response.json()["status"], "OK")

    def test_new_sender_gets_exactly_one_link(self, delay):
        self.receive("new-user@example.com")
        self.assertMailSend(template=self.activation, to="new-user@example.com")
        self.assertMailSend(template=self.registered, expected_count=0)

    def test_password_without_verified_address_gets_link(self, delay):
        user = UserFactory()
        self.receive(user.email)
        self.assertMailSend(template=self.activation, to=user.email)
        self.assertMailSend(template=self.registered, expected_count=0)
        self.assertIn("jest powiązany z kontem", mail.outbox[0].body)

    def test_link_is_rate_limited(self, delay):
        user = UserFactory()
        self.receive(user.email)
        self.receive(user.email)
        self.assertEqual(Case.objects.filter(client=user).count(), 2)
        self.assertMailSend(template=self.activation, to=user.email)

    def test_verified_address_gets_case_registered(self, delay):
        user = UserFactory()
        EmailAddress.objects.create(user=user, email=user.email, verified=True)
        self.receive(user.email)
        self.assertMailSend(template=self.registered, to=user.email)
        self.assertMailSend(template=self.activation, expected_count=0)

    def add_case(self, **data):
        data = {
            "newcase-name": "Subject",
            "newcase-text": "Text",
            "turnstile": "valid",
            **data,
        }
        with patch("turnstile.fields.TurnstileField.validate", return_value=True):
            response = self.client.post(reverse("letters:add"), data=data)
        self.assertEqual(response.status_code, 302)
        return [str(message) for message in get_messages(response.wsgi_request)]

    def login_staff(self):
        staff = StaffFactory()
        assign_perm("cases.can_select_client", staff)
        assign_perm("users.can_view_other", staff)
        self.client.force_login(staff)

    def test_staff_learns_that_client_got_a_link(self, delay):
        client = UserFactory()
        self.login_staff()
        shown = self.add_case(**{"newcase-client": client.pk})
        self.assertMailSend(template=self.activation, to=client.email)
        self.assertIn("otrzymał link aktywacyjny", shown[-1])
        shown = self.add_case(**{"newcase-client": client.pk})
        self.assertMailSend(template=self.activation, to=client.email)
        self.assertIn("w ciągu ostatniej doby", shown[-1])

    def test_staff_learns_that_new_client_got_a_link(self, delay):
        self.login_staff()
        shown = self.add_case(**{"newcase-email": "new-client@example.com"})
        self.assertMailSend(template=self.activation, to="new-client@example.com")
        self.assertIn("otrzymał link aktywacyjny", shown[-1])

    def test_staff_sees_no_note_for_confirmed_client(self, delay):
        client = UserFactory()
        client.confirm_mailbox()
        self.login_staff()
        self.assertEqual(len(self.add_case(**{"newcase-client": client.pk})), 1)

    def test_team_member_as_client_gets_no_link(self, delay):
        client = StaffFactory()
        self.login_staff()
        shown = self.add_case(**{"newcase-client": client.pk})
        self.assertMailSend(template=self.activation, expected_count=0)
        self.assertMailSend(template=self.registered, expected_count=0)
        self.assertIn("jest konto zespołu", shown[-1])

    def test_client_learns_about_the_link(self, delay):
        self.client.force_login(UserFactory())
        self.assertIn("wysłaliśmy Ci link aktywacyjny", self.add_case()[-1])
        self.assertIn("w ciągu ostatniej doby", self.add_case()[-1])

    def test_anonymous_sees_only_the_general_message(self, delay):
        shown = self.add_case(
            **{
                "newcase-email_registration": "anonymous@example.com",
                "newcase-giodo": "on",
            }
        )
        self.assertEqual(shown, [str(NEW_CASE_ANONYMOUS_TEXT)])


class LetterActivationLinkTestCase(AssertSendMailMixin, TestCase):
    """Mail about a letter leads a client to activation until the address is
    confirmed, whether or not the account has a password."""

    def get_mail(self, client):
        letter = LetterFactory(case__client=client, status=Letter.STATUS.done)
        letter.send_notification(actor=StaffFactory(), verb="created")
        return next(message for message in mail.outbox if client.email in message.to)

    def test_password_without_confirmed_address_gets_link(self):
        message = self.get_mail(UserFactory())
        self.assertIn("/aktywuj/", message.body)
        self.assertIn("/aktywuj/", message.alternatives[0][0])

    def test_team_member_as_client_gets_no_link(self):
        message = self.get_mail(StaffFactory())
        self.assertNotIn("/aktywuj/", message.body)
        self.assertNotIn("/aktywuj/", message.alternatives[0][0])

    def test_google_account_with_confirmed_address_gets_no_link(self):
        client = UserFactory()
        client.set_unusable_password()
        client.save()
        client.confirm_mailbox()
        message = self.get_mail(client)
        self.assertNotIn("/aktywuj/", message.body)
        self.assertNotIn("/aktywuj/", message.alternatives[0][0])


class LetterRowToolsTestCase(TestCase):
    def test_controls_have_polish_text_alternatives(self):
        content = LetterAjaxDatatableView.render_row_tools_column_def()[
            "defaultContent"
        ]
        self.assertIn('alt="Pokaż szczegóły"', content)
        self.assertIn('alt="Ukryj szczegóły"', content)


class ProtectedMediaViewTestCase(TestCase):
    def setUp(self):
        self.attachment = AttachmentFactory(letter__status=Letter.STATUS.done)
        self.letter = self.attachment.letter
        self.case = self.letter.case
        self.attachment_url = f"/media/{self.attachment.attachment.name}"
        self.eml_url = f"/media/{self.letter.eml.name}"

    def _login_with_case_access(self, **kwargs):
        user = UserFactory(**kwargs)
        assign_perm("cases.can_view", user, self.case)
        self.client.login(username=user.username, password="pass")
        return user

    def _content(self, resp):
        return b"".join(resp.streaming_content)

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(self.attachment_url)
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith(reverse(settings.LOGIN_URL)))

    def test_user_with_case_access_downloads_attachment(self):
        self._login_with_case_access()
        resp = self.client.get(self.attachment_url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("attachment;", resp["Content-Disposition"])
        self.attachment.attachment.open("rb")
        try:
            self.assertEqual(self._content(resp), self.attachment.attachment.read())
        finally:
            self.attachment.attachment.close()

    def test_user_with_case_access_downloads_eml(self):
        self._login_with_case_access()
        resp = self.client.get(self.eml_url)
        self.assertEqual(resp.status_code, 200)
        self._content(resp)

    def test_user_without_case_access_gets_404(self):
        self.client.login(username=UserFactory().username, password="pass")
        self.assertEqual(self.client.get(self.attachment_url).status_code, 404)
        self.assertEqual(self.client.get(self.eml_url).status_code, 404)

    def test_staff_without_case_access_gets_404(self):
        user = UserFactory(is_staff=True)
        self.client.login(username=user.username, password="pass")
        self.assertEqual(self.client.get(self.attachment_url).status_code, 404)

    def test_client_cannot_download_staff_only_letter_files(self):
        self.letter.status = Letter.STATUS.staff
        self.letter.save()
        self._login_with_case_access()
        self.assertEqual(self.client.get(self.attachment_url).status_code, 404)
        self.assertEqual(self.client.get(self.eml_url).status_code, 404)

    def test_staff_with_case_access_downloads_staff_only_letter_files(self):
        self.letter.status = Letter.STATUS.staff
        self.letter.save()
        self._login_with_case_access(is_staff=True)
        resp = self.client.get(self.attachment_url)
        self.assertEqual(resp.status_code, 200)
        self._content(resp)

    def test_logged_in_user_sees_profile_picture(self) -> None:
        url = get_avatar_url(UserFactory())
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(UserFactory())
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/jpeg")
        self._content(resp)

    def test_only_staff_sees_original_profile_picture(self) -> None:
        url = UserFactory().picture.url
        for is_staff, status in ((False, 404), (True, 200)):
            self.client.force_login(UserFactory(is_staff=is_staff))
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, status)
            if is_staff:
                self._content(resp)

    def test_path_outside_the_profile_pictures_gets_404(self) -> None:
        self.client.force_login(UserFactory(is_staff=True))
        for path in (
            f"cache/../{self.attachment.attachment.name}",
            f"avatars/../{self.letter.eml.name}",
            "cache/../../../etc/passwd",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(f"/media/{path}").status_code, 404)

    def test_unsupported_path_gets_404(self):
        self._login_with_case_access()
        self.assertEqual(self.client.get("/media/other/file.txt").status_code, 404)

    def test_traversal_path_gets_404(self):
        self._login_with_case_access()
        resp = self.client.get("/media/letters/../../config/settings/common.py")
        self.assertEqual(resp.status_code, 404)

    def test_missing_file_on_disk_gets_404(self):
        self._login_with_case_access()
        os.remove(self.attachment.attachment.path)
        self.assertEqual(self.client.get(self.attachment_url).status_code, 404)


class LetterCreateViewTestCase(TestCase):
    def setUp(self):
        self.case = CaseFactory()
        self.url = reverse("letters:add", kwargs={"case_pk": self.case.pk})

    def _login(self, user):
        self.client.login(username=user.username, password="pass")

    def test_anonymous_redirected_to_login(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_user_without_add_record_permission_forbidden(self):
        self._login(UserFactory())
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {}).status_code, 403)

    def test_missing_case_gets_404(self):
        self._login(UserFactory())
        url = reverse("letters:add", kwargs={"case_pk": self.case.pk + 1000})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_user_with_add_record_permission_gets_form(self):
        user = UserFactory()
        assign_perm("cases.can_add_record", user, self.case)
        self._login(user)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "letters/form_add.html")
        self.assertEqual(resp.context["case"], self.case)
        self.assertIn("attachments_form", resp.context)


class LetterUpdateViewTestCase(TestCase):
    def setUp(self):
        self.author = UserFactory(is_staff=True)
        self.letter = LetterFactory(created_by=self.author)
        self.case = self.letter.case
        self.url = reverse("letters:edit", kwargs={"pk": self.letter.pk})

    def _login(self, user):
        self.client.login(username=user.username, password="pass")

    def test_author_with_change_own_permission_gets_form(self):
        assign_perm("cases.can_change_own_record", self.author, self.case)
        self._login(self.author)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "letters/form_edit.html")
        self.assertEqual(resp.context["case"], self.case)

    def test_author_without_change_own_permission_forbidden(self):
        self._login(self.author)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_other_user_with_only_change_own_permission_forbidden(self):
        other = UserFactory(is_staff=True)
        assign_perm("cases.can_change_own_record", other, self.case)
        self._login(other)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_other_user_with_change_all_permission_gets_form(self):
        other = UserFactory(is_staff=True)
        assign_perm("cases.can_change_all_record", other, self.case)
        self._login(other)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_anonymous_forbidden(self):
        # No LoginRequiredMixin here: the per-case permission check rejects
        # anonymous users with 403 instead of redirecting to the login page.
        self.assertEqual(self.client.get(self.url).status_code, 403)


class LetterListViewTestCase(TestCase):
    url = reverse_lazy("letters:list")

    def _login(self, user):
        self.client.login(username=user.username, password="pass")

    def test_anonymous_redirected_to_login(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_staff_gets_status_filter(self):
        self._login(UserFactory(is_staff=True))
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("status", resp.context["filter"].form.fields)

    def test_client_sees_only_done_letters_of_own_cases(self):
        user = UserFactory()
        done = LetterFactory(status=Letter.STATUS.done)
        staff_only = LetterFactory(case=done.case, status=Letter.STATUS.staff)
        other = LetterFactory(status=Letter.STATUS.done)
        assign_perm("cases.can_view", user, done.case)
        self._login(user)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("status", resp.context["filter"].form.fields)
        letters = list(resp.context["object_list"])
        self.assertIn(done, letters)
        self.assertNotIn(staff_only, letters)
        self.assertNotIn(other, letters)


class LetterTableViewTestCase(TestCase):
    def test_renders_table_with_ajax_url(self):
        user = UserFactory(is_staff=True)
        self.client.login(username=user.username, password="pass")
        resp = self.client.get(reverse("letters:table"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.context["ajax_datatable_url"],
            reverse("letters:letters_table_ajax_data"),
        )

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(reverse("letters:table"))
        self.assertEqual(resp.status_code, 302)


class LetterAjaxDatatableRowDetailsTestCase(TestCase):
    url = reverse_lazy("letters:letters_table_ajax_data")

    def _details(self, pk):
        return self.client.post(
            self.url,
            {"action": "details", "pk": pk},
            headers={"accept": "application/json"},
        )

    def _login_with_case_access(self, letter, **kwargs):
        user = UserFactory(**kwargs)
        assign_perm("cases.can_view", user, letter.case)
        self.client.login(username=user.username, password="pass")
        return user

    def test_staff_with_access_gets_letter_details(self):
        letter = LetterFactory(text="line one\r\nline two")
        self._login_with_case_access(letter, is_staff=True)
        html = self._details(letter.pk).json()["html"]
        self.assertIn("line one<br>line two", html)
        self.assertNotIn("\r", html)

    def test_user_without_case_access_cannot_read_letter_details(self):
        letter = LetterFactory(text="confidential-letter-text")
        user = UserFactory()
        self.client.login(username=user.username, password="pass")
        resp = self._details(letter.pk)
        self.assertEqual(resp.status_code, 404)
        self.assertNotContains(resp, "confidential-letter-text", status_code=404)

    def test_staff_without_case_access_cannot_read_letter_details(self):
        letter = LetterFactory(text="confidential-letter-text")
        user = UserFactory(is_staff=True)
        self.client.login(username=user.username, password="pass")
        self.assertEqual(self._details(letter.pk).status_code, 404)

    def test_client_cannot_read_staff_only_letter_details(self):
        letter = LetterFactory(status=Letter.STATUS.staff, text="internal-note")
        self._login_with_case_access(letter)
        resp = self._details(letter.pk)
        self.assertEqual(resp.status_code, 404)
        self.assertNotContains(resp, "internal-note", status_code=404)

    def test_client_with_access_gets_done_letter_details(self):
        letter = LetterFactory(status=Letter.STATUS.done, text="reply-to-client")
        self._login_with_case_access(letter)
        self.assertIn("reply-to-client", self._details(letter.pk).json()["html"])

    def test_missing_letter_gets_404(self):
        letter = LetterFactory()
        self._login_with_case_access(letter, is_staff=True)
        self.assertEqual(self._details(letter.pk + 1000).status_code, 404)

    def test_letter_details_escape_plain_fields(self):
        letter = LetterFactory(
            name="<img src=x onerror=alert(1)>",
            signature="<script>alert(2)</script>",
            text="<b>text</b>",
        )
        self._login_with_case_access(letter, is_staff=True)
        html = self._details(letter.pk).json()["html"]
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("<b>text</b>", html)
        self.assertIn("&lt;b&gt;text&lt;/b&gt;", html)

    def test_letter_details_sanitize_stored_raw_html(self):
        letter = LetterFactory()
        # Bypass write-side sanitising, like rows saved before it existed.
        Letter.objects.filter(pk=letter.pk).update(
            html='<p onclick="alert(1)">kept</p><script>alert(2)</script>'
        )
        self._login_with_case_access(letter, is_staff=True)
        html = self._details(letter.pk).json()["html"]
        self.assertIn("<p>kept</p>", html)
        self.assertNotIn("onclick", html)
        self.assertNotIn("<script>", html)
