import datetime
import json
import re
from io import StringIO
from unittest.mock import patch

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.models import ProtectedError
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.html import escape
from guardian.shortcuts import assign_perm
from test_plus.test import TestCase

from poradnia.advicer.models import (
    Advice,
    Area,
    InstitutionKind,
    Issue,
    PersonKind,
    Scope,
)
from poradnia.ai_assistant.models import N8nCaseTagsRequest
from poradnia.cases.factories import CaseFactory
from poradnia.users.factories import StaffFactory, UserFactory
from poradnia.utils.tests.mixins import AdminTestCaseMixin

from .factories import (
    AdviceFactory,
    AreaFactory,
    InstitutionKindFactory,
    IssueFactory,
    PersonKindFactory,
    ScopeFactory,
)
from .views import AdviceAjaxDatatableView


class PermissionMixin:
    def setUp(self):
        super().setUp()
        self.user = StaffFactory()

    def login(self, username=None):
        self.client.login(username=username or self.user.username, password="pass")

    def test_anonymous_denied(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 403)

    def test_normal_user_denied(self):
        self.login(username=UserFactory().username)
        self.test_anonymous_denied()


class TemplateUsedMixin:
    def test_template_used(self):
        self.login()
        resp = self.client.get(self.url)
        self.assertTemplateUsed(resp, self.template_name)


class InstanceMixin:
    def setUp(self):
        super().setUp()
        self.instance = AdviceFactory(advicer=self.user)

    def test_contains_subject(self):
        self.login()
        resp = self.client.get(self.url)
        self.assertContains(resp, self.instance.subject)

    def test_hide_unvisible(self):
        self.login()
        resp = self.client.get(
            AdviceFactory(advicer=self.user, visible=False).get_absolute_url()
        )
        self.assertEqual(resp.status_code, 404)


class AdviceStrTestCase(TestCase):
    def test_uses_subject(self):
        obj = AdviceFactory(subject="Own", ai_assistant_tags={"subject": "AI"})
        self.assertEqual(str(obj), "Own")

    def test_falls_back_to_ai_subject(self):
        obj = AdviceFactory(subject="", ai_assistant_tags={"subject": "AI"})
        self.assertEqual(str(obj), "AI")

    def test_falls_back_to_pk(self):
        for tags in (None, {}, {"subject": ""}):
            with self.subTest(tags=tags):
                obj = AdviceFactory(subject=None, ai_assistant_tags=tags)
                self.assertEqual(str(obj), "Tag #%d" % obj.pk)


class AdviceListTestCase(PermissionMixin, TemplateUsedMixin, TestCase):
    url = reverse_lazy("advicer:list")
    template_name = "advicer/advice_filter.html"

    def test_hide_unvisible(self):
        self.login()
        obj = AdviceFactory(visible=False)
        resp = self.client.get(self.url)
        self.assertNotContains(resp, obj.subject)

    def _show_visible_for(self, **kwargs):
        obj = AdviceFactory(**kwargs)
        resp = self.client.get(self.url)
        self.assertContains(resp, obj.subject)

    def test_show_visible_for_advicer(self):
        self.login()
        self._show_visible_for(advicer=self.user)

    def test_show_visible_for_created_by(self):
        self.login()
        self._show_visible_for(created_by=self.user)

    def test_show_comment_in_list(self):
        self.login()
        obj = AdviceFactory(advicer=self.user)
        resp = self.client.get(self.url)
        self.assertContains(resp, obj.comment)


class AdviceUpdateTestCase(InstanceMixin, PermissionMixin, TemplateUsedMixin, TestCase):
    template_name = "advicer/advice_form.html"

    def setUp(self):
        super().setUp()
        self.instance = AdviceFactory(advicer=self.user)
        self.url = reverse("advicer:update", kwargs={"pk": self.instance.pk})

    def test_contains_subject(self):
        self.login()
        resp = self.client.get(self.url)
        self.assertContains(resp, self.instance.subject)

    def test_keeps_already_assigned_inactive_issue(self):
        scope = ScopeFactory(is_dip=True)
        issue = IssueFactory(is_dip=True)
        self.instance.issues.set([issue])
        issue.active = False
        issue.save()
        self.login()
        resp = self.client.post(
            self.url,
            data={
                "scope": scope.pk,
                "issues": [issue.pk],
                "area": [AreaFactory(is_dip=True).pk],
                "person_kind": PersonKindFactory().pk,
                "institution_kind": InstitutionKindFactory().pk,
                "advicer": self.user.pk,
                "grant_on": datetime.datetime.now(),
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(list(self.instance.issues.all()), [issue])

    def test_legacy_advice_without_case_saves_without_case(self):
        self.assertIsNone(self.instance.case)
        self.login()
        resp = self.client.post(
            self.url,
            data={
                "scope": ScopeFactory(is_dip=True).pk,
                "issues": [IssueFactory(is_dip=True).pk],
                "area": [AreaFactory(is_dip=True).pk],
                "person_kind": PersonKindFactory().pk,
                "institution_kind": InstitutionKindFactory().pk,
                "advicer": self.user.pk,
                "grant_on": datetime.datetime.now(),
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.instance.refresh_from_db()
        self.assertIsNone(self.instance.case)


class AdviceCreateTestCase(PermissionMixin, TemplateUsedMixin, TestCase):
    template_name = "advicer/advice_form.html"
    url = reverse_lazy("advicer:create")

    def setUp(self):
        super().setUp()
        self.user = StaffFactory(username="john")
        self.scope = ScopeFactory(is_dip=True)
        self.issue = IssueFactory(is_dip=True)
        self.area = AreaFactory(is_dip=True)
        self.person_kind = PersonKindFactory()
        self.institution_kind = InstitutionKindFactory()
        self.case = self._permitted_case()

    def _permitted_case(self):
        case = CaseFactory()
        assign_perm("cases.can_view", self.user, case)
        return case

    def _post(self, **data):
        self.login()
        payload = {
            "case": self.case.pk,
            "scope": self.scope.pk,
            "issues": [self.issue.pk],
            "area": [self.area.pk],
            "person_kind": self.person_kind.pk,
            "institution_kind": self.institution_kind.pk,
            "advicer": self.user.pk,
            "grant_on": datetime.datetime.now(),
        }
        payload.update(data)
        return self.client.post(
            self.url, data={k: v for k, v in payload.items() if v is not None}
        )

    def test_keep_issues(self):
        resp = self._post(issues=[self.issue.pk])
        self.assertEqual(resp.status_code, 302)
        advice = Advice.objects.last()
        self.assertTrue(advice.issues.filter(pk=self.issue.pk).exists())
        self.assertEqual(advice.scope, self.scope)
        self.assertEqual(advice.case, self.case)

    def test_case_required(self):
        resp = self._post(case=None)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("case", resp.context["form"].errors)
        self.assertFalse(Advice.objects.exists())

    def test_case_choices_exclude_cases_with_advice(self):
        tagged = self._permitted_case()
        AdviceFactory(case=tagged)
        hidden_tagged = self._permitted_case()
        AdviceFactory(case=hidden_tagged, visible=False)
        not_permitted = CaseFactory()
        self.login()
        resp = self.client.get(self.url)
        choices = resp.context["form"].fields["case"].queryset
        self.assertQuerySetEqual(choices, [self.case], ordered=False)
        self.assertNotIn(tagged, choices)
        self.assertNotIn(hidden_tagged, choices)
        self.assertNotIn(not_permitted, choices)

    def test_rejects_case_with_advice(self):
        tagged = self._permitted_case()
        AdviceFactory(case=tagged)
        resp = self._post(case=tagged.pk)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("case", resp.context["form"].errors)
        self.assertEqual(Advice.objects.count(), 1)

    def test_case_from_query_string_is_locked(self):
        self.login()
        resp = self.client.get(f"{self.url}?case={self.case.pk}")
        self.assertEqual(resp.status_code, 200)
        field = resp.context["form"].fields["case"]
        self.assertTrue(field.disabled)
        self.assertTrue(field.required)

    def test_scope_required(self):
        resp = self._post(scope=None, issues=[self.issue.pk])
        self.assertEqual(resp.status_code, 200)
        self.assertIn("scope", resp.context["form"].errors)
        self.assertFalse(Advice.objects.exists())

    def test_tag_fields_required(self):
        fields = ("issues", "area", "person_kind", "institution_kind")
        resp = self._post(**{name: None for name in fields})
        self.assertEqual(resp.status_code, 200)
        errors = resp.context["form"].errors
        for name in fields:
            self.assertIn(name, errors)
        self.assertFalse(Advice.objects.exists())

    def test_native_required_only_on_plain_selects(self):
        self.login()
        resp = self.client.get(self.url)
        content = resp.content.decode()
        for name in ("scope", "person_kind", "institution_kind"):
            self.assertRegex(content, rf'<select name="{name}"[^>]* required')
        # Autocomplete <select>s are visually hidden; see AdviceForm.
        for name in ("issues", "area"):
            self.assertNotRegex(content, rf'<select name="{name}"[^>]* required')

    def test_rejects_issue_and_area_not_matching_scope(self):
        issue = IssueFactory(is_dip=False, is_slapp=True, name="SLAPP issue")
        area = AreaFactory(is_dip=True, is_local_government=True, name="LG area")
        resp = self._post(issues=[issue.pk], area=[area.pk])
        self.assertEqual(resp.status_code, 200)
        errors = resp.context["form"].errors
        self.assertIn("SLAPP issue", errors["issues"][0])
        self.assertIn("LG area", errors["area"][0])
        self.assertFalse(Advice.objects.exists())

    def test_rejects_new_inactive_issue_and_area(self):
        issue = IssueFactory(is_dip=True, active=False, name="Old issue")
        area = AreaFactory(is_dip=True, active=False, name="Old area")
        resp = self._post(issues=[issue.pk], area=[area.pk])
        self.assertEqual(resp.status_code, 200)
        errors = resp.context["form"].errors
        self.assertIn("Old issue", errors["issues"][0])
        self.assertIn("Old area", errors["area"][0])
        self.assertFalse(Advice.objects.exists())

    def test_accepts_matching_issue_and_area(self):
        resp = self._post(issues=[self.issue.pk], area=[self.area.pk])
        self.assertEqual(resp.status_code, 302)

    def test_inactive_scope_not_offered(self):
        inactive = ScopeFactory(active=False)
        resp = self._post(scope=inactive.pk)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("scope", resp.context["form"].errors)

    def test_form_forwards_scope_and_renders_status_region(self):
        self.login()
        resp = self.client.get(self.url)
        self.assertContains(resp, 'id="advice-scope-status"')
        self.assertContains(resp, 'role="status"')
        self.assertContains(resp, "advicer/advice_form.js")
        self.assertContains(resp, "scope_filtered")


class AdviceFormTagHelperButtonsTestCase(InstanceMixin, PermissionMixin, TestCase):
    FIELDS = ("scope", "issues", "area", "person_kind", "institution_kind")

    def setUp(self):
        super().setUp()
        self.url = reverse("advicer:update", kwargs={"pk": self.instance.pk})

    def test_buttons_next_to_labels_on_edit_and_create(self):
        self.login()
        for url in (self.url, reverse("advicer:create")):
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                for name in self.FIELDS:
                    helper_url = reverse("advicer:tag_helpers", kwargs={"field": name})
                    self.assertEqual(
                        html.count(f'data-tag-helper-url="{helper_url}"'), 1
                    )
                    # The button follows the field's <label>, outside it, so
                    # the field's accessible name is unchanged.
                    label = re.search(
                        rf'<label\s+for="id_{name}"[^>]*>(.*?)</label>\s*<button',
                        html,
                        re.S,
                    )
                    self.assertIsNotNone(label, name)
                    self.assertNotIn("<button", label.group(1))
                self.assertNotIn('data-tag-helper-url="/porady/opisy-tagow/jst/', html)


class AdviceTagHelpersViewTestCase(PermissionMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("advicer:tag_helpers", kwargs={"field": "scope"})
        flags = {
            "is_dip": True,
            "is_local_government": False,
            "is_slapp": False,
            "is_out_of_scope": False,
        }
        other_flags = dict(flags, is_dip=False, is_slapp=True)
        self.scope = ScopeFactory(
            name="DIP scope", tag_helper="Scope <b>help</b>", **flags
        )
        self.inactive_scope = ScopeFactory(name="Old scope", active=False, **flags)
        self.issue = IssueFactory(name="DIP issue", tag_helper="Issue help", **flags)
        self.other_issue = IssueFactory(name="SLAPP issue", **other_flags)
        self.inactive_issue = IssueFactory(name="Old issue", active=False, **flags)
        self.area = AreaFactory(name="DIP area", tag_helper="", **flags)

    def get(self, field, **params):
        self.login()
        return self.client.get(
            reverse("advicer:tag_helpers", kwargs={"field": field}), params
        )

    def test_scope_lists_active_scopes_escaped(self):
        resp = self.get("scope")
        self.assertContains(resp, 'id="adviceTagHelperModal"')
        self.assertContains(resp, "Opis tagu: Zakres poradnictwa")
        self.assertContains(resp, "<strong>DIP scope</strong>")
        self.assertContains(resp, "Scope &lt;b&gt;help&lt;/b&gt;")
        self.assertNotContains(resp, "Old scope")
        # Fits the viewport; the body scrolls and is keyboard-focusable.
        self.assertContains(resp, "modal-dialog modal-dialog-scrollable")
        self.assertContains(
            resp,
            '<div class="modal-body" tabindex="0" role="region" '
            'aria-labelledby="adviceTagHelperModalLabel">',
        )

    def test_scope_keeps_selected_inactive_scope(self):
        resp = self.get("scope", scope=self.inactive_scope.pk)
        self.assertContains(resp, "<strong>Old scope</strong>")

    def test_issues_filtered_by_selected_scope(self):
        resp = self.get("issues", scope=self.scope.pk)
        self.assertContains(resp, "<strong>DIP issue</strong>")
        self.assertContains(resp, "Issue help")
        self.assertNotContains(resp, "SLAPP issue")
        self.assertNotContains(resp, "Old issue")

    def test_issues_and_area_need_a_scope(self):
        for field in ("issues", "area"):
            for params in ({}, {"scope": "abc"}, {"scope": 999999}):
                with self.subTest(field=field, params=params):
                    resp = self.get(field, **params)
                    self.assertContains(resp, "Najpierw wybierz zakres poradnictwa")
                    self.assertNotContains(resp, "<strong>")

    def test_empty_helper_shows_placeholder(self):
        resp = self.get("area", scope=self.scope.pk)
        self.assertRegex(
            resp.content.decode(), r"<strong>DIP area</strong>\s*<div[^>]*>---</div>"
        )

    def test_no_matching_choices_shows_empty_message(self):
        # A scope whose flag combination no active issue has.
        lonely_scope = ScopeFactory(
            name="Lonely scope",
            is_dip=True,
            is_local_government=True,
            is_slapp=True,
            is_out_of_scope=False,
        )
        resp = self.get("issues", scope=lonely_scope.pk)
        self.assertContains(resp, "Brak dostępnych wartości.")
        self.assertNotContains(resp, "<strong>")

    def test_person_and_institution_kinds_list_all(self):
        PersonKindFactory(name="Person A", tag_helper="Person help")
        InstitutionKindFactory(name="Institution A", tag_helper="Institution help")
        self.assertContains(self.get("person_kind"), "<strong>Person A</strong>")
        self.assertContains(
            self.get("institution_kind"), "<strong>Institution A</strong>"
        )

    def test_unknown_field_404(self):
        self.assertEqual(self.get("jst").status_code, 404)
        self.assertEqual(self.get("subject").status_code, 404)


class AdviceDeleteTestCase(InstanceMixin, PermissionMixin, TemplateUsedMixin, TestCase):
    template_name = "advicer/advice_confirm_delete.html"

    def setUp(self):
        super().setUp()
        self.instance = AdviceFactory(advicer=self.user)
        self.url = reverse("advicer:delete", kwargs={"pk": self.instance.pk})

    def test_field_update(self):
        self.login()
        self.assertTrue(self.instance.visible)
        self.client.post(self.url)  # Perform action
        self.assertFalse(Advice.objects.get(pk=self.instance.pk).visible)

    def test_object_delete(self):
        self.login()
        self.client.post(self.url)
        self.assertFalse(Advice.objects.visible().filter(pk=self.instance.pk).exists())


class AdviceDetailTestCase(InstanceMixin, PermissionMixin, TemplateUsedMixin, TestCase):
    template_name = "advicer/advice_detail.html"

    def setUp(self):
        super().setUp()
        self.url = reverse("advicer:detail", kwargs={"pk": self.instance.pk})

    def test_linebreaks_in_comment(self):
        obj = AdviceFactory(created_by=self.user, comment="Lorem\nipsum")
        self.login()
        resp = self.client.get(obj.get_absolute_url())
        self.assertContains(resp, "Lorem<br>ipsum")

    def test_no_thumbs_without_tags_request(self):
        self.login()
        resp = self.client.get(self.url)
        self.assertNotContains(resp, "fa-thumbs-up")
        self.assertNotContains(resp, "fa-thumbs-down")

    def test_both_thumbs_grey_when_unreviewed(self):
        tags_request = N8nCaseTagsRequest.objects.create(
            request_id="thumb-req-1", environment="TEST", question="q"
        )
        self.instance.ai_tags_request = tags_request
        self.instance.save()
        self.login()
        resp = self.client.get(self.url)
        self.assertContains(resp, "fa-thumbs-up")
        self.assertContains(resp, "fa-thumbs-down")
        self.assertNotContains(resp, "ai-thumb-up ai-thumb-active")
        self.assertNotContains(resp, "ai-thumb-down ai-thumb-active")

    def test_thumb_up_active_when_accepted(self):
        tags_request = N8nCaseTagsRequest.objects.create(
            request_id="thumb-req-2",
            environment="TEST",
            question="q",
            accepted_by=self.user,
            accepted_at=timezone.now(),
        )
        self.instance.ai_tags_request = tags_request
        self.instance.save()
        self.login()
        resp = self.client.get(self.url)
        self.assertContains(resp, "fa-thumbs-up")
        self.assertNotContains(resp, "fa-thumbs-down")

    def test_thumb_down_active_and_muted_when_rejected(self):
        tags_request = N8nCaseTagsRequest.objects.create(
            request_id="thumb-req-3",
            environment="TEST",
            question="q",
            rejected_by=self.user,
            rejected_at=timezone.now(),
            rejection_reason="Not relevant",
        )
        self.instance.ai_tags_request = tags_request
        self.instance.ai_assistant_tags = {"subject": "AI subject"}
        self.instance.save()
        self.login()
        resp = self.client.get(self.url)
        self.assertNotContains(resp, "fa-thumbs-up")
        self.assertContains(resp, "fa-thumbs-down")
        self.assertContains(resp, "ai-suggestion-rejected")
        self.assertContains(resp, "Not relevant")

    def _attach_tags_request(self, response, request_id="scope-reason-req"):
        tags_request = N8nCaseTagsRequest.objects.create(
            request_id=request_id,
            environment="TEST",
            question="q",
            response=response,
        )
        self.instance.ai_tags_request = tags_request
        self.instance.save()
        return tags_request

    def test_scope_reason_button_and_modal_rendered(self):
        self._attach_tags_request(
            json.dumps(
                {
                    "scope": 1,
                    "scope_check": {
                        "team_said_out_of_scope": False,
                        "excluded_scopes": "DIP: odrzucono <b>bo</b> brak wniosku",
                    },
                }
            )
        )
        self.login()
        resp = self.client.get(self.url)
        self.assertContains(resp, 'data-bs-target="#aiScopeReasonModal"', count=1)
        self.assertContains(resp, 'id="aiScopeReasonModal"', count=1)
        self.assertContains(resp, "DIP: odrzucono &lt;b&gt;bo&lt;/b&gt; brak wniosku")
        self.assertNotContains(resp, "<b>bo</b>")

    def test_scope_reason_dict_format_rendered_as_list(self):
        self._attach_tags_request(
            json.dumps(
                {
                    "scope": 1,
                    "scope_check": {
                        "team_said_out_of_scope": False,
                        "excluded_scopes": {
                            "Inne": "Nie wskazano <b>skargi</b>.",
                            "SLAPP": "  Nie opisano pozwu.  ",
                            "Pusty": "   ",
                            "Liczba": 5,
                            "  ": "bez nazwy",
                        },
                    },
                }
            )
        )
        self.login()
        resp = self.client.get(self.url)
        self.assertContains(resp, 'data-bs-target="#aiScopeReasonModal"', count=1)
        self.assertContains(resp, 'id="aiScopeReasonModal"', count=1)
        modal = self._scope_reason_modal(resp)
        self.assertIn(
            "<strong>Inne</strong> — Nie wskazano &lt;b&gt;skargi&lt;/b&gt;.", modal
        )
        self.assertIn("<strong>SLAPP</strong> — Nie opisano pozwu.</li>", modal)
        self.assertLess(modal.index("Inne"), modal.index("SLAPP"))
        self.assertEqual(modal.count("<li"), 2)
        self.assertNotIn("Pusty", modal)
        self.assertNotIn("Liczba", modal)
        self.assertNotIn("bez nazwy", modal)
        self.assertNotIn("<b>skargi</b>", modal)

    def _scope_reason_modal(self, resp):
        html = resp.content.decode()
        start = html.index('id="aiScopeReasonModal"')
        return html[start:]

    def test_scope_reason_modal_shows_ai_scope_tag_helper(self):
        scope = ScopeFactory(name="AI scope", tag_helper="Use <i>when</i> FOI")
        self.instance.ai_assistant_tags = {"scope": scope.pk}
        self.instance.save()
        self._attach_tags_request(
            json.dumps({"scope_check": {"excluded_scopes": "SLAPP: nie"}})
        )
        self.login()
        modal = self._scope_reason_modal(self.client.get(self.url))
        self.assertIn("Opis tagu: AI scope", modal)
        self.assertIn("Use &lt;i&gt;when&lt;/i&gt; FOI", modal)
        self.assertLess(
            modal.index("Use &lt;i&gt;when&lt;/i&gt; FOI"), modal.index("SLAPP: nie")
        )

    def test_scope_reason_modal_tag_helper_placeholder(self):
        cases = {
            "empty helper": ScopeFactory(name="Bare scope", tag_helper="").pk,
            "unknown scope": 999999,
            "no ai scope": None,
        }
        for label, scope_pk in cases.items():
            with self.subTest(label):
                self.instance.ai_assistant_tags = (
                    {"scope": scope_pk} if scope_pk is not None else {}
                )
                self.instance.save()
                self._attach_tags_request(
                    json.dumps({"scope_check": {"excluded_scopes": "SLAPP: nie"}}),
                    request_id=f"scope-reason-{label}",
                )
                self.login()
                modal = self._scope_reason_modal(self.client.get(self.url))
                self.assertRegex(modal, r">\s*---\s*</div>")
                if label == "empty helper":
                    self.assertIn("Opis tagu: Bare scope", modal)
                else:
                    self.assertRegex(modal, r"<em>Opis tagu</em>")

    TAG_HELPER_MODALS = {
        "issues": ("aiIssuesHelperModal", "Zagadnienia"),
        "area": ("aiAreaHelperModal", "Obszar"),
        "person_kind": ("aiPersonKindHelperModal", "Rodzaj osoby"),
        "institution_kind": ("aiInstitutionKindHelperModal", "Rodzaj instytucji"),
    }

    def _modal_html(self, resp, modal_id):
        html = resp.content.decode()
        start = html.index(f'id="{modal_id}"')
        end = html.find('class="modal fade"', start)
        return html[start : end if end != -1 else len(html)]

    def test_tag_helper_buttons_and_modals_rendered(self):
        issue_a = IssueFactory(name="Issue A", tag_helper="Helper <b>A</b>")
        issue_b = IssueFactory(name="Issue B", tag_helper="")
        area = AreaFactory(name="Area X", tag_helper="Area helper")
        person_kind = PersonKindFactory(name="Person X", tag_helper="Person helper")
        institution_kind = InstitutionKindFactory(
            name="Institution X", tag_helper="Institution helper"
        )
        self.instance.ai_assistant_tags = {
            "issues": [issue_a.pk, issue_b.pk],
            "area": [area.pk],
            "person_kind": person_kind.pk,
            "institution_kind": institution_kind.pk,
        }
        self.instance.save()
        self.login()
        resp = self.client.get(self.url)
        for modal_id, label in self.TAG_HELPER_MODALS.values():
            with self.subTest(modal_id):
                self.assertContains(resp, f'data-bs-target="#{modal_id}"', count=1)
                self.assertContains(resp, f'aria-label="Opis tagu: {label}"')
                modal = self._modal_html(resp, modal_id)
                self.assertIn(f"Opis tagu: {label}</h2>", modal)
        issues_modal = self._modal_html(resp, "aiIssuesHelperModal")
        self.assertIn("<em>Issue A</em>", issues_modal)
        self.assertIn("Helper &lt;b&gt;A&lt;/b&gt;", issues_modal)
        self.assertNotIn("<b>A</b>", issues_modal)
        self.assertIn("<em>Issue B</em>", issues_modal)
        self.assertRegex(issues_modal, r">---</div>")
        self.assertIn("Area helper", self._modal_html(resp, "aiAreaHelperModal"))
        self.assertIn(
            "Person helper", self._modal_html(resp, "aiPersonKindHelperModal")
        )
        self.assertIn(
            "Institution helper",
            self._modal_html(resp, "aiInstitutionKindHelperModal"),
        )

    def test_tag_helper_buttons_hidden_without_ai_values(self):
        for tags in (None, {}, {"issues": [], "area": []}, {"issues": [999999]}):
            with self.subTest(tags=tags):
                self.instance.ai_assistant_tags = tags
                self.instance.save()
                self.login()
                resp = self.client.get(self.url)
                for modal_id, _label in self.TAG_HELPER_MODALS.values():
                    self.assertNotContains(resp, modal_id)

    def test_scope_reason_hidden_without_excluded_scopes(self):
        for response in (
            "",
            "not json",
            json.dumps({"scope": 1}),
            json.dumps({"scope_check": {"team_said_out_of_scope": True}}),
            json.dumps({"scope_check": {"excluded_scopes": "   "}}),
            json.dumps({"scope_check": {"excluded_scopes": {}}}),
            json.dumps({"scope_check": {"excluded_scopes": {"SLAPP": " "}}}),
            json.dumps({"scope_check": {"excluded_scopes": ["SLAPP"]}}),
            json.dumps({"scope_check": "DIP"}),
        ):
            with self.subTest(response=response):
                N8nCaseTagsRequest.objects.all().delete()
                self._attach_tags_request(response)
                self.login()
                resp = self.client.get(self.url)
                self.assertNotContains(resp, "aiScopeReasonModal")

    def test_scope_reason_hidden_without_tags_request(self):
        self.login()
        resp = self.client.get(self.url)
        self.assertNotContains(resp, "aiScopeReasonModal")


class AdviceAiTagsAcceptViewTestCase(InstanceMixin, PermissionMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.issue = IssueFactory()
        self.area = AreaFactory()
        self.person_kind = PersonKindFactory()
        self.institution_kind = InstitutionKindFactory()
        self.scope = ScopeFactory()
        self.instance.issues.add(IssueFactory())
        self.instance.area.add(AreaFactory())
        self.tags_request = N8nCaseTagsRequest.objects.create(
            request_id="accept-req-1", environment="TEST", question="q"
        )
        self.instance.ai_tags_request = self.tags_request
        self.instance.ai_assistant_tags = {
            "subject": "AI subject",
            "summary": "AI summary",
            "person_kind": self.person_kind.pk,
            "institution_kind": self.institution_kind.pk,
            "scope": self.scope.pk,
            "issues": [self.issue.pk],
            "area": [self.area.pk],
            "comment": "AI comment",
        }
        self.instance.save()
        self.url = reverse("advicer:ai_tags_accept", kwargs={"pk": self.instance.pk})

    def test_contains_subject(self):
        # This is a POST-only action endpoint, unlike the GET-based detail
        # view InstanceMixin's test_contains_subject assumes.
        self.login()
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 405)

    def test_anonymous_denied(self):
        resp = self.client.post(self.url)
        self.assertEqual(resp.status_code, 403)

    def test_normal_user_denied(self):
        self.login(username=UserFactory().username)
        resp = self.client.post(self.url)
        self.assertEqual(resp.status_code, 403)

    def test_applies_all_ai_fields_and_replaces_m2m(self):
        self.login()
        self.client.post(self.url)
        self.instance.refresh_from_db()
        self.assertEqual(self.instance.subject, "AI subject")
        self.assertEqual(self.instance.summary, "AI summary")
        self.assertEqual(self.instance.person_kind_id, self.person_kind.pk)
        self.assertEqual(self.instance.institution_kind_id, self.institution_kind.pk)
        self.assertEqual(self.instance.scope_id, self.scope.pk)
        self.assertEqual(
            set(self.instance.issues.values_list("pk", flat=True)), {self.issue.pk}
        )
        self.assertEqual(
            set(self.instance.area.values_list("pk", flat=True)), {self.area.pk}
        )

    def test_swapped_partial_keeps_scope_reason_modal(self):
        self.tags_request.response = json.dumps(
            {"scope_check": {"excluded_scopes": "SLAPP: brak pozwu"}}
        )
        self.tags_request.save()
        self.login()
        resp = self.client.post(self.url)
        self.assertContains(resp, 'id="aiScopeReasonModal"')
        self.assertContains(resp, "SLAPP: brak pozwu")

    def test_keeps_existing_scope_when_tags_have_no_scope(self):
        existing = ScopeFactory()
        self.instance.scope = existing
        del self.instance.ai_assistant_tags["scope"]
        self.instance.save()
        self.login()
        self.client.post(self.url)
        self.instance.refresh_from_db()
        self.assertEqual(self.instance.scope_id, existing.pk)

    def test_ai_scope_returns_suggested_scope_name(self):
        self.scope.name = "AI suggested scope"
        self.scope.save()
        self.assertEqual(self.instance.ai_scope, "AI suggested scope")

    def test_does_not_override_comment(self):
        original_comment = self.instance.comment
        self.login()
        self.client.post(self.url)
        self.instance.refresh_from_db()
        self.assertEqual(self.instance.comment, original_comment)
        self.assertNotEqual(self.instance.comment, "AI comment")

    def test_sets_modified_by(self):
        self.login()
        self.client.post(self.url)
        self.instance.refresh_from_db()
        self.assertEqual(self.instance.modified_by, self.user)

    def test_marks_request_accepted(self):
        self.login()
        self.client.post(self.url)
        self.tags_request.refresh_from_db()
        self.assertEqual(self.tags_request.accepted_by, self.user)
        self.assertIsNotNone(self.tags_request.accepted_at)
        self.assertIsNone(self.tags_request.rejected_at)

    def test_logs_change_entry(self):
        self.login()
        self.client.post(self.url)
        entry = LogEntry.objects.get(
            content_type=ContentType.objects.get_for_model(Advice),
            object_id=self.instance.pk,
        )
        self.assertEqual(entry.action_flag, CHANGE)

    def test_noop_when_no_tags_request(self):
        self.instance.ai_tags_request = None
        self.instance.save()
        original_subject = self.instance.subject
        self.login()
        resp = self.client.post(self.url)
        self.assertEqual(resp.status_code, 200)
        self.instance.refresh_from_db()
        self.assertEqual(self.instance.subject, original_subject)


class AdviceAiTagsRejectViewTestCase(InstanceMixin, PermissionMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.tags_request = N8nCaseTagsRequest.objects.create(
            request_id="reject-req-1", environment="TEST", question="q"
        )
        self.instance.ai_tags_request = self.tags_request
        self.instance.ai_assistant_tags = {"subject": "AI subject"}
        self.instance.save()
        self.url = reverse("advicer:ai_tags_reject", kwargs={"pk": self.instance.pk})

    def test_contains_subject(self):
        # This is a POST-only action endpoint, unlike the GET-based detail
        # view InstanceMixin's test_contains_subject assumes.
        self.login()
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 405)

    def test_anonymous_denied(self):
        resp = self.client.post(self.url, data={"rejection_reason": "no"})
        self.assertEqual(resp.status_code, 403)

    def test_normal_user_denied(self):
        self.login(username=UserFactory().username)
        resp = self.client.post(self.url, data={"rejection_reason": "no"})
        self.assertEqual(resp.status_code, 403)

    def test_blank_reason_returns_400(self):
        self.login()
        resp = self.client.post(self.url, data={"rejection_reason": "   "})
        self.assertEqual(resp.status_code, 400)
        self.tags_request.refresh_from_db()
        self.assertIsNone(self.tags_request.rejected_at)

    def test_missing_reason_returns_400(self):
        self.login()
        resp = self.client.post(self.url)
        self.assertEqual(resp.status_code, 400)

    def test_marks_request_rejected(self):
        self.login()
        self.client.post(self.url, data={"rejection_reason": "Not relevant"})
        self.tags_request.refresh_from_db()
        self.assertEqual(self.tags_request.rejected_by, self.user)
        self.assertIsNotNone(self.tags_request.rejected_at)
        self.assertEqual(self.tags_request.rejection_reason, "Not relevant")
        self.assertIsNone(self.tags_request.accepted_at)

    def test_does_not_change_advice_fields(self):
        original_subject = self.instance.subject
        self.login()
        self.client.post(self.url, data={"rejection_reason": "Not relevant"})
        self.instance.refresh_from_db()
        self.assertEqual(self.instance.subject, original_subject)

    def test_noop_when_no_tags_request(self):
        self.instance.ai_tags_request = None
        self.instance.save()
        self.login()
        resp = self.client.post(self.url, data={"rejection_reason": "Not relevant"})
        self.assertEqual(resp.status_code, 200)


class AdviceQuerySetTestCase(TestCase):
    def test_for_user(self):
        self.assertFalse(
            Advice.objects.for_user(UserFactory())
            .filter(pk=AdviceFactory().pk)
            .exists()
        )
        # has perm
        user = UserFactory()
        assign_perm("advicer.can_view_all_advices", user)
        self.assertTrue(
            Advice.objects.for_user(user).filter(pk=AdviceFactory().pk).exists()
        )
        # advicer
        user = UserFactory()
        self.assertTrue(
            Advice.objects.for_user(user)
            .filter(pk=AdviceFactory(advicer=user).pk)
            .exists()
        )
        # created_by
        self.assertTrue(
            Advice.objects.for_user(user)
            .filter(pk=AdviceFactory(created_by=user).pk)
            .exists()
        )

    def test_visible(self):
        self.assertTrue(
            Advice.objects.visible().filter(pk=AdviceFactory(visible=True).pk).exists()
        )
        self.assertFalse(
            Advice.objects.visible().filter(pk=AdviceFactory(visible=False).pk).exists()
        )


class AdviceAiReviewFlagsQuerySetTestCase(TestCase):
    def setUp(self):
        self.advice = AdviceFactory()

    def _flags(self):
        return Advice.objects.with_ai_review_flags().get(pk=self.advice.pk)

    def test_no_ai_data_all_flags_false(self):
        obj = self._flags()
        self.assertFalse(obj.has_ai_tag_suggestion)
        self.assertFalse(obj.has_ai_tag_suggestion_to_review)

    def test_has_ai_tag_suggestion_true_when_linked(self):
        tags_request = N8nCaseTagsRequest.objects.create(
            request_id="tags-1", environment="TEST", question="q"
        )
        self.advice.ai_tags_request = tags_request
        self.advice.save(update_fields=["ai_tags_request"])
        obj = self._flags()
        self.assertTrue(obj.has_ai_tag_suggestion)
        self.assertTrue(obj.has_ai_tag_suggestion_to_review)

    def test_has_ai_tag_suggestion_to_review_false_once_accepted(self):
        tags_request = N8nCaseTagsRequest.objects.create(
            request_id="tags-2",
            environment="TEST",
            question="q",
            accepted_at=timezone.now(),
        )
        self.advice.ai_tags_request = tags_request
        self.advice.save(update_fields=["ai_tags_request"])
        obj = self._flags()
        self.assertTrue(obj.has_ai_tag_suggestion)
        self.assertFalse(obj.has_ai_tag_suggestion_to_review)

    def test_has_ai_tag_suggestion_to_review_false_once_rejected(self):
        tags_request = N8nCaseTagsRequest.objects.create(
            request_id="tags-3",
            environment="TEST",
            question="q",
            rejected_at=timezone.now(),
            rejection_reason="not relevant",
        )
        self.advice.ai_tags_request = tags_request
        self.advice.save(update_fields=["ai_tags_request"])
        obj = self._flags()
        self.assertTrue(obj.has_ai_tag_suggestion)
        self.assertFalse(obj.has_ai_tag_suggestion_to_review)


class AdviceAdminTestCase(AdminTestCaseMixin, TestCase):
    user_factory_cls = UserFactory
    factory_cls = AdviceFactory
    model = Advice


class IssueActiveAsJsonTestCase(TestCase):
    def test_excludes_inactive(self):
        inactive = IssueFactory(active=False)
        data = json.loads(Issue.active_as_json())
        self.assertNotIn(inactive.pk, [item["id"] for item in data])

    def test_includes_active(self):
        issue = IssueFactory(active=True)
        data = json.loads(Issue.active_as_json())
        self.assertIn(issue.pk, [item["id"] for item in data])

    def test_fields(self):
        issue = IssueFactory(active=True)
        data = json.loads(Issue.active_as_json())
        item = next(d for d in data if d["id"] == issue.pk)
        self.assertEqual(
            set(item.keys()),
            {
                "id",
                "name",
                "tag_helper",
                "is_dip",
                "is_local_government",
                "is_slapp",
                "is_out_of_scope",
            },
        )

    def test_is_out_of_scope_value(self):
        in_scope = IssueFactory(active=True)
        out_of_scope = IssueFactory(active=True, is_out_of_scope=True)
        data = {d["id"]: d for d in json.loads(Issue.active_as_json())}
        self.assertFalse(data[in_scope.pk]["is_out_of_scope"])
        self.assertTrue(data[out_of_scope.pk]["is_out_of_scope"])


class AreaActiveAsJsonTestCase(TestCase):
    def test_excludes_inactive(self):
        inactive = AreaFactory(active=False)
        data = json.loads(Area.active_as_json())
        self.assertNotIn(inactive.pk, [item["id"] for item in data])

    def test_includes_active(self):
        area = AreaFactory(active=True)
        data = json.loads(Area.active_as_json())
        self.assertIn(area.pk, [item["id"] for item in data])

    def test_fields(self):
        area = AreaFactory(active=True)
        data = json.loads(Area.active_as_json())
        item = next(d for d in data if d["id"] == area.pk)
        self.assertEqual(
            set(item.keys()),
            {
                "id",
                "name",
                "tag_helper",
                "is_dip",
                "is_local_government",
                "is_slapp",
                "is_out_of_scope",
            },
        )

    def test_is_out_of_scope_value(self):
        in_scope = AreaFactory(active=True)
        out_of_scope = AreaFactory(active=True, is_out_of_scope=True)
        data = {d["id"]: d for d in json.loads(Area.active_as_json())}
        self.assertFalse(data[in_scope.pk]["is_out_of_scope"])
        self.assertTrue(data[out_of_scope.pk]["is_out_of_scope"])


class ScopeActiveAsJsonTestCase(TestCase):
    def test_excludes_inactive(self):
        inactive = ScopeFactory(active=False)
        data = json.loads(Scope.active_as_json())
        self.assertNotIn(inactive.pk, [item["id"] for item in data])

    def test_includes_active(self):
        scope = ScopeFactory(active=True)
        data = json.loads(Scope.active_as_json())
        self.assertIn(scope.pk, [item["id"] for item in data])

    def test_fields(self):
        scope = ScopeFactory(active=True)
        data = json.loads(Scope.active_as_json())
        item = next(d for d in data if d["id"] == scope.pk)
        self.assertEqual(
            set(item.keys()),
            {
                "id",
                "name",
                "tag_helper",
                "is_dip",
                "is_local_government",
                "is_slapp",
                "is_out_of_scope",
            },
        )


class ScopeMatchesTestCase(TestCase):
    FLAGS = ("is_dip", "is_local_government", "is_slapp", "is_out_of_scope")

    def _flags(self, *true_flags):
        return {flag: flag in true_flags for flag in self.FLAGS}

    def test_equal_flags_match(self):
        scope = ScopeFactory(**self._flags("is_dip", "is_slapp"))
        self.assertTrue(
            scope.matches(IssueFactory(**self._flags("is_dip", "is_slapp")))
        )

    def test_subset_or_superset_does_not_match(self):
        scope = ScopeFactory(**self._flags("is_dip", "is_slapp"))
        self.assertFalse(scope.matches(IssueFactory(**self._flags("is_dip"))))
        self.assertFalse(
            scope.matches(
                AreaFactory(**self._flags("is_dip", "is_slapp", "is_out_of_scope"))
            )
        )

    def test_all_false_scope_matches_only_all_false(self):
        scope = ScopeFactory(**self._flags())
        self.assertTrue(scope.matches(AreaFactory(**self._flags())))
        self.assertFalse(scope.matches(AreaFactory(**self._flags("is_dip"))))


class AdviceScopeTestCase(TestCase):
    def test_scope_is_optional(self):
        advice = AdviceFactory()
        advice.refresh_from_db()
        self.assertIsNone(advice.scope)

    def test_scope_is_saved(self):
        scope = ScopeFactory()
        advice = AdviceFactory(scope=scope)
        advice.refresh_from_db()
        self.assertEqual(advice.scope, scope)
        self.assertIn(advice, scope.advice_set.all())

    def test_delete_referenced_scope_is_protected(self):
        scope = ScopeFactory()
        advice = AdviceFactory(scope=scope)
        with self.assertRaises(ProtectedError):
            scope.delete()
        self.assertTrue(Scope.objects.filter(pk=scope.pk).exists())
        self.assertTrue(Advice.objects.filter(pk=advice.pk).exists())

    def test_delete_unreferenced_scope(self):
        scope = ScopeFactory()
        scope.delete()
        self.assertFalse(Scope.objects.filter(pk=scope.pk).exists())

    def test_delete_advice_keeps_scope(self):
        scope = ScopeFactory()
        advice = AdviceFactory(scope=scope)
        advice.delete()
        self.assertTrue(Scope.objects.filter(pk=scope.pk).exists())


class PersonKindActiveAsJsonTestCase(TestCase):
    def test_excludes_inactive(self):
        inactive = PersonKindFactory(active=False)
        data = json.loads(PersonKind.active_as_json())
        self.assertNotIn(inactive.pk, [item["id"] for item in data])

    def test_includes_active(self):
        person_kind = PersonKindFactory(active=True)
        data = json.loads(PersonKind.active_as_json())
        self.assertIn(person_kind.pk, [item["id"] for item in data])

    def test_fields(self):
        person_kind = PersonKindFactory(active=True)
        data = json.loads(PersonKind.active_as_json())
        item = next(d for d in data if d["id"] == person_kind.pk)
        self.assertEqual(
            set(item.keys()),
            {"id", "name", "tag_helper", "is_undefined"},
        )


class InstitutionKindActiveAsJsonTestCase(TestCase):
    def test_excludes_inactive(self):
        inactive = InstitutionKindFactory(active=False)
        data = json.loads(InstitutionKind.active_as_json())
        self.assertNotIn(inactive.pk, [item["id"] for item in data])

    def test_includes_active(self):
        institution_kind = InstitutionKindFactory(active=True)
        data = json.loads(InstitutionKind.active_as_json())
        self.assertIn(institution_kind.pk, [item["id"] for item in data])

    def test_fields(self):
        institution_kind = InstitutionKindFactory(active=True)
        data = json.loads(InstitutionKind.active_as_json())
        item = next(d for d in data if d["id"] == institution_kind.pk)
        self.assertEqual(
            set(item.keys()),
            {"id", "name", "tag_helper", "is_undefined"},
        )


class PersonKindAdminTestCase(AdminTestCaseMixin, TestCase):
    user_factory_cls = UserFactory
    factory_cls = PersonKindFactory
    model = PersonKind


class InstitutionKindAdminTestCase(AdminTestCaseMixin, TestCase):
    user_factory_cls = UserFactory
    factory_cls = InstitutionKindFactory
    model = InstitutionKind


def autocomplete_results(response_text):
    """
    Parse an autocomplete-light HTML fragment response into (id, label) pairs.

    Note, that this function drops a lot of information. For each autocomplete
    endpoint, there should exists a test that validates the whole fragment and
    does not utilize this function.
    """
    return [
        (int(value), label)
        for value, label in re.findall(
            r'<div data-value="([^"]*)">(.*?)</div>', response_text
        )
    ]


def autocomplete_ids(response_text):
    return [pk for pk, _label in autocomplete_results(response_text)]


class IssueAutocompleteViewTestCase(TestCase):
    url = reverse_lazy("advicer:issue-autocomplete")

    def test_regular_user_cannot_access(self):
        user = UserFactory()
        IssueFactory(name="issue-1")

        self.client.force_login(user)

        response = self.client.get(self.url, {"q": "issue"})
        self.assertNotEqual(response.status_code, 200)

    def test_response_format(self):
        """
        Validate that the response contains all data that we want to render in
        the UI.
        """
        user = StaffFactory()
        issue = IssueFactory(name="issue")

        self.client.force_login(user)

        response = self.client.get(self.url, {"q": "issue"})
        self.assertEqual(response.status_code, 200)

        results = autocomplete_results(response.text)
        self.assertEqual(len(results), 1)

        result_id, result_label = results[0]
        self.assertEqual(result_id, issue.id)
        self.assertEqual(result_label, escape(issue.name))

    def test_search_results(self):
        """
        Validate the endpoint's response to various queries.
        """
        user = StaffFactory()

        # Create a few issues to search for.
        issue_1 = IssueFactory(name="issue-1")
        issue_2 = IssueFactory(name="issue-2")
        issue_3 = IssueFactory(name="issue-3")

        self.client.force_login(user)

        # Search for a common fragment. Multiple matches expected.
        response_common = self.client.get(self.url, {"q": "issue"})
        self.assertEqual(response_common.status_code, 200)
        # The order is not validated here.
        self.assertEqual(
            set(autocomplete_ids(response_common.text)),
            {issue_1.id, issue_2.id, issue_3.id},
        )

        # Search for a unique fragment. Single match expected.
        response_unique = self.client.get(self.url, {"q": "2"})
        self.assertEqual(response_unique.status_code, 200)
        self.assertEqual(autocomplete_ids(response_unique.text), [issue_2.id])

        # Search for a non-existent fragment. No matches expected.
        response_nonexistent = self.client.get(self.url, {"q": "some-unknown-id"})
        self.assertEqual(response_nonexistent.status_code, 200)
        self.assertEqual(autocomplete_ids(response_nonexistent.text), [])


class AreaAutocompleteViewTestCase(TestCase):
    url = reverse_lazy("advicer:area-autocomplete")

    def test_regular_user_cannot_access(self):
        user = UserFactory()
        AreaFactory(name="area-1")

        self.client.force_login(user)

        response = self.client.get(self.url, {"q": "area"})
        self.assertNotEqual(response.status_code, 200)

    def test_response_format(self):
        """
        Validate that the response contains all data that we want to render in
        the UI.
        """
        user = StaffFactory()
        area = AreaFactory(name="area")

        self.client.force_login(user)

        response = self.client.get(self.url, {"q": "area"})
        self.assertEqual(response.status_code, 200)

        results = autocomplete_results(response.text)
        self.assertEqual(len(results), 1)

        result_id, result_label = results[0]
        self.assertEqual(result_id, area.id)
        self.assertEqual(result_label, escape(area.name))

    def test_search_results(self):
        """
        Validate the endpoint's response to various queries.
        """
        user = StaffFactory()

        # Create a few areas to search for.
        area_1 = AreaFactory(name="area-1")
        area_2 = AreaFactory(name="area-2")
        area_3 = AreaFactory(name="area-3")

        self.client.force_login(user)

        # Search for a common fragment. Multiple matches expected.
        response_common = self.client.get(self.url, {"q": "area"})
        self.assertEqual(response_common.status_code, 200)
        # The order is not validated here.
        self.assertEqual(
            set(autocomplete_ids(response_common.text)),
            {area_1.id, area_2.id, area_3.id},
        )

        # Search for a unique fragment. Single match expected.
        response_unique = self.client.get(self.url, {"q": "2"})
        self.assertEqual(response_unique.status_code, 200)
        self.assertEqual(autocomplete_ids(response_unique.text), [area_2.id])

        # Search for a non-existent fragment. No matches expected.
        response_nonexistent = self.client.get(self.url, {"q": "some-unknown-id"})
        self.assertEqual(response_nonexistent.status_code, 200)
        self.assertEqual(autocomplete_ids(response_nonexistent.text), [])


class ScopeFilteredAutocompleteTestMixin:
    url = None
    factory_cls = None

    def setUp(self):
        self.client.force_login(StaffFactory())
        flags = {
            "is_dip": True,
            "is_local_government": True,
            "is_slapp": False,
            "is_out_of_scope": False,
        }
        self.scope = ScopeFactory(**flags)
        self.matching = self.factory_cls(name="item-match", **flags)
        # Shares is_dip but differs on is_local_government: not equal, no match.
        self.partial = self.factory_cls(
            name="item-partial", **{**flags, "is_local_government": False}
        )

    def _get(self, forwarded):
        return self.client.get(
            self.url, {"q": "item", "forward": json.dumps(forwarded)}
        )

    def test_scope_filtered_returns_only_items_with_equal_flags(self):
        response = self._get({"scope": str(self.scope.pk), "scope_filtered": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(autocomplete_ids(response.text), [self.matching.pk])

    def test_scope_filtered_excludes_inactive(self):
        self.matching.active = False
        self.matching.save()
        response = self._get({"scope": str(self.scope.pk), "scope_filtered": True})
        self.assertEqual(autocomplete_ids(response.text), [])

    def test_without_marker_includes_inactive(self):
        self.matching.active = False
        self.matching.save()
        response = self._get({})
        self.assertIn(self.matching.pk, autocomplete_ids(response.text))

    def test_scope_filtered_without_scope_returns_nothing(self):
        response = self._get({"scope_filtered": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(autocomplete_ids(response.text), [])

    def test_scope_filtered_with_unknown_scope_returns_nothing(self):
        response = self._get({"scope": "999999", "scope_filtered": True})
        self.assertEqual(autocomplete_ids(response.text), [])

    def test_without_marker_ignores_scope(self):
        # The advice list filter uses the same endpoint without a scope.
        response = self._get({})
        self.assertEqual(
            set(autocomplete_ids(response.text)), {self.matching.pk, self.partial.pk}
        )


class IssueAutocompleteScopeTestCase(ScopeFilteredAutocompleteTestMixin, TestCase):
    url = reverse_lazy("advicer:issue-autocomplete")
    factory_cls = IssueFactory


class AreaAutocompleteScopeTestCase(ScopeFilteredAutocompleteTestMixin, TestCase):
    url = reverse_lazy("advicer:area-autocomplete")
    factory_cls = AreaFactory


class AssignAdviceScopesCommandTestCase(TestCase):
    def setUp(self):
        Scope.objects.all().delete()
        self.dip = ScopeFactory(name="dip", is_dip=True)
        self.slapp = ScopeFactory(name="slapp", is_dip=False, is_slapp=True)
        self.dip_issue = IssueFactory(is_dip=True)
        self.slapp_issue = IssueFactory(is_dip=False, is_slapp=True)

    def run_command(self, answer="y"):
        out = StringIO()
        with patch("builtins.input", return_value=answer) as mock_input:
            call_command("assign_advice_scopes", stdout=out)
        self.mock_input = mock_input
        return out.getvalue()

    def advice(self, *issues, **kwargs):
        advice = AdviceFactory(**kwargs)
        advice.issues.set(issues)
        return advice

    def assertScope(self, advice, scope):
        advice.refresh_from_db()
        self.assertEqual(advice.scope, scope)

    def test_duplicate_active_flags_report_and_exit(self):
        ScopeFactory(name="dip-copy", is_dip=True)
        advice = self.advice(self.dip_issue)
        with self.assertRaisesMessage(CommandError, "is_dip: dip, dip-copy"):
            self.run_command()
        self.assertScope(advice, None)

    def test_inactive_scopes_are_not_considered(self):
        ScopeFactory(name="dip-old", is_dip=True, active=False)
        advice = self.advice(self.dip_issue)
        self.run_command()
        self.assertScope(advice, self.dip)

    def test_assigns_when_confirmed(self):
        dip_advice = self.advice(self.dip_issue, IssueFactory(is_dip=True))
        slapp_advice = self.advice(self.slapp_issue)
        output = self.run_command()
        self.assertScope(dip_advice, self.dip)
        self.assertScope(slapp_advice, self.slapp)
        self.assertIn("Advices without a scope: 2", output)
        self.assertIn("assignable: 2", output)
        self.assertIn("Assigned 2 advice(s).", output)

    def test_declined_changes_nothing(self):
        advice = self.advice(self.dip_issue)
        output = self.run_command(answer="n")
        self.assertScope(advice, None)
        self.assertIn("no changes made", output)

    def test_skips_advice_without_issues(self):
        advice = self.advice()
        output = self.run_command()
        self.assertScope(advice, None)
        self.assertIn("no issues: 1", output)
        self.mock_input.assert_not_called()

    def test_counts_advices_without_issues_and_case(self):
        self.advice()
        self.advice(case=CaseFactory())
        output = self.run_command()
        self.assertIn("no issues: 2", output)
        self.assertIn("no case: 1", output)

    def test_skips_advice_with_mixed_issue_flags(self):
        advice = self.advice(self.dip_issue, self.slapp_issue)
        output = self.run_command()
        self.assertScope(advice, None)
        self.assertIn("issues with mixed flags: 1", output)

    def test_skips_advice_when_no_active_scope_matches(self):
        advice = self.advice(IssueFactory(is_dip=False, is_out_of_scope=True))
        output = self.run_command()
        self.assertScope(advice, None)
        self.assertIn("no active scope for flags: 1", output)
        self.assertIn("is_out_of_scope: 1", output)

    def test_existing_scope_is_kept(self):
        advice = self.advice(self.dip_issue, scope=self.slapp)
        output = self.run_command()
        self.assertScope(advice, self.slapp)
        self.assertIn("Advices without a scope: 0", output)

    def test_area_flags_are_ignored(self):
        advice = self.advice(self.dip_issue)
        advice.area.set([AreaFactory(is_dip=False, is_slapp=True)])
        self.run_command()
        self.assertScope(advice, self.dip)


class AdviceAjaxDatatableRowsMixin:
    url = reverse_lazy("advicer:advice_table_ajax_data")

    def get_columns(self):
        resp = self.client.post(self.url, {"action": "initialize"})
        return resp.json()["columns"]

    def get_rows(self, scope_search="", searches=None):
        if searches is None:
            searches = {"scope_name": scope_search}
        data = {
            "draw": 1,
            "start": 0,
            "length": 20,
            "search[value]": "",
            "search[regex]": "false",
            "helped_yes": 1,
            "helped_no": 1,
            "helped_blank": 1,
            "visible_yes": 1,
            "visible_no": 1,
        }
        for name in (
            "interesting_case",
            "for_knowledge_base",
            "has_ai_tag_suggestion",
            "has_ai_tag_suggestion_to_review",
        ):
            data[f"{name}_yes"] = 1
            data[f"{name}_no"] = 1
        for index, column in enumerate(self.get_columns()):
            data[f"columns[{index}][data]"] = column["name"]
            data[f"columns[{index}][name]"] = column["name"]
            data[f"columns[{index}][searchable]"] = "true"
            data[f"columns[{index}][orderable]"] = "true"
            data[f"columns[{index}][search][regex]"] = "false"
            data[f"columns[{index}][search][value]"] = searches.get(column["name"], "")
        resp = self.client.post(self.url, data)
        self.assertEqual(resp.status_code, 200)
        return resp.json()["data"]


class AdviceLinkTestCase(TestCase):
    def test_visible_advice_links_to_detail(self):
        advice = AdviceFactory(subject="Shown")
        self.assertEqual(
            advice.render_advice_link(),
            f'<a href="{advice.get_absolute_url()}">Shown</a>',
        )

    def test_deleted_advice_is_plain_text(self):
        # AdviceDetail 404s on visible=False, so no link may point there.
        advice = AdviceFactory(subject="Gone", visible=False)
        html = advice.render_advice_link()
        self.assertNotIn("<a ", html)
        self.assertNotIn(advice.get_absolute_url(), html)
        self.assertIn("Gone", html)
        self.assertIn("(usunięta)", html)


class AdviceAjaxDatatableDeletedRowTestCase(AdviceAjaxDatatableRowsMixin, TestCase):
    def setUp(self):
        self.user = StaffFactory()
        assign_perm("advicer.can_view_all_advices", self.user)
        self.client.login(username=self.user.username, password="pass")
        self.shown = AdviceFactory(subject="shown-row", advicer=self.user)
        self.gone = AdviceFactory(subject="gone-row", advicer=self.user, visible=False)

    def test_deleted_row_listed_without_link(self):
        subjects = [row["subject"] for row in self.get_rows()]
        shown = next(s for s in subjects if "shown-row" in s)
        gone = next(s for s in subjects if "gone-row" in s)
        self.assertIn(f'href="{self.shown.get_absolute_url()}"', shown)
        self.assertNotIn("<a ", gone)
        self.assertIn("(usunięta)", gone)


class AdviceAjaxDatatableScopeTestCase(AdviceAjaxDatatableRowsMixin, TestCase):
    def setUp(self):
        self.user = StaffFactory()
        assign_perm("advicer.can_view_all_advices", self.user)
        self.client.login(username=self.user.username, password="pass")
        AdviceFactory(scope=ScopeFactory(name="scope-column"), advicer=self.user)
        AdviceFactory(advicer=self.user)

    def test_scope_column_has_filter_choices(self):
        column = next(c for c in self.get_columns() if c["name"] == "scope_name")
        self.assertEqual(column["title"], str(Scope._meta.verbose_name))
        self.assertIn("scope-column", str(column["choices"]))

    def test_rows_show_scope_name(self):
        names = {row["scope_name"] or "" for row in self.get_rows()}
        self.assertEqual(names, {"scope-column", ""})

    def test_filter_by_scope(self):
        rows = self.get_rows("scope-column")
        self.assertEqual([row["scope_name"] for row in rows], ["scope-column"])


class AdviceAjaxDatatableAiFallbackTestCase(AdviceAjaxDatatableRowsMixin, TestCase):
    """
    Empty scope/issues/area/person kind/institution kind cells fall back to the
    advice's non-rejected AI suggestion (with an "AI" badge), and the column
    filters match that fallback too.
    """

    BADGE = "AI<span class"  # superscript marker + hidden text

    def setUp(self):
        self.user = StaffFactory()
        assign_perm("advicer.can_view_all_advices", self.user)
        self.client.login(username=self.user.username, password="pass")
        self.scope = ScopeFactory(name="Zakres <x>")
        self.other_scope = ScopeFactory(name="Inny zakres")
        self.issue_a = IssueFactory(name="Problem B")
        self.issue_b = IssueFactory(name="Problem A")
        self.area = AreaFactory(name="Dziedzina")
        self.person_kind = PersonKindFactory(name="Osoba")
        self.institution_kind = InstitutionKindFactory(name="Instytucja")
        self.ai_tags = {
            "scope": self.scope.pk,
            "issues": [self.issue_a.pk, self.issue_b.pk],
            "area": [self.area.pk],
            "person_kind": self.person_kind.pk,
            "institution_kind": self.institution_kind.pk,
        }

    def make_advice(self, subject, rejected=False, with_request=True, **kwargs):
        tags_request = None
        if with_request:
            tags_request = N8nCaseTagsRequest.objects.create(
                request_id=f"req-{subject}",
                environment="TEST",
                question="q",
                rejected_at=timezone.now() if rejected else None,
            )
        advice = AdviceFactory(
            subject=subject,
            advicer=self.user,
            ai_assistant_tags=self.ai_tags,
            ai_tags_request=tags_request,
            **kwargs,
        )
        return advice

    def rows_by_subject(self, searches=None):
        return {
            re.sub(r"<[^>]+>", "", row["subject"]): row
            for row in self.get_rows(searches=searches or {})
        }

    def test_empty_fields_show_ai_suggestion_with_badge(self):
        self.make_advice("ai-only")
        row = self.rows_by_subject()["ai-only"]
        self.assertIn("Zakres &lt;x&gt;", row["scope_name"])
        self.assertNotIn("<x>", row["scope_name"])
        self.assertIn("Problem A, Problem B", row["issues"])
        self.assertIn("Dziedzina", row["area"])
        self.assertIn("Osoba", row["person_kind_name"])
        self.assertIn("Instytucja", row["institution_kind_name"])
        for column in AdviceAjaxDatatableView.AI_FALLBACK_COLUMNS:
            self.assertIn(self.BADGE, row[column], column)
            self.assertIn("Sugestia AI", row[column], column)

    def test_real_values_win_over_ai_suggestion(self):
        advice = self.make_advice(
            "real",
            scope=self.other_scope,
            person_kind=PersonKindFactory(name="Prawdziwa osoba"),
        )
        advice.issues.add(IssueFactory(name="Prawdziwy problem"))
        row = self.rows_by_subject()["real"]
        self.assertEqual(row["scope_name"], "Inny zakres")
        self.assertEqual(row["issues"], "Prawdziwy problem")
        self.assertEqual(row["person_kind_name"], "Prawdziwa osoba")
        # Columns still empty keep the fallback.
        self.assertIn(self.BADGE, row["area"])
        self.assertIn(self.BADGE, row["institution_kind_name"])

    def test_rejected_suggestion_not_shown(self):
        self.make_advice("rejected", rejected=True)
        row = self.rows_by_subject()["rejected"]
        for column in AdviceAjaxDatatableView.AI_FALLBACK_COLUMNS:
            self.assertFalse(row[column], column)

    def test_suggestion_without_tags_request_shown(self):
        self.make_advice("no-request", with_request=False)
        row = self.rows_by_subject()["no-request"]
        self.assertIn(self.BADGE, row["scope_name"])

    def test_filters_match_real_value_or_ai_fallback(self):
        self.make_advice("ai-only")
        self.make_advice("rejected", rejected=True)
        real = self.make_advice("real", scope=self.scope)
        real.issues.add(self.issue_a)
        real.area.add(self.area)
        real.person_kind = self.person_kind
        real.institution_kind = self.institution_kind
        real.save()
        # Real value set to something else: the AI suggestion is ignored.
        other = self.make_advice(
            "other",
            scope=self.other_scope,
            person_kind=PersonKindFactory(name="Inna osoba"),
            institution_kind=InstitutionKindFactory(name="Inna instytucja"),
        )
        other.issues.add(IssueFactory(name="Inny problem"))
        other.area.add(AreaFactory(name="Inna dziedzina"))
        AdviceFactory(subject="untagged", advicer=self.user)

        searches = {
            "scope_name": "Zakres <x>",
            "issues": "Problem B",
            "area": "Dziedzina",
            "person_kind_name": "Osoba",
            "institution_kind_name": "Instytucja",
        }
        for column, value in searches.items():
            with self.subTest(column=column):
                rows = self.rows_by_subject({column: value})
                self.assertEqual(set(rows), {"ai-only", "real"})

    def test_filter_with_multiple_values(self):
        self.make_advice("ai-only")
        AdviceFactory(subject="real", advicer=self.user, scope=self.other_scope)
        AdviceFactory(subject="untagged", advicer=self.user)
        rows = self.rows_by_subject({"scope_name": "Zakres <x>|Inny zakres"})
        self.assertEqual(set(rows), {"ai-only", "real"})

    def test_filter_without_separator_treats_value_literally(self):
        self.make_advice("ai-only")
        AdviceFactory(subject="real", advicer=self.user, scope=self.other_scope)
        with patch.object(AdviceAjaxDatatableView, "search_values_separator", ""):
            self.assertEqual(
                set(self.rows_by_subject({"scope_name": "Inny zakres"})), {"real"}
            )
            self.assertEqual(
                set(self.rows_by_subject({"scope_name": "Zakres <x>|Inny zakres"})),
                set(),
            )

    def test_non_ai_column_filter_uses_default_filtering(self):
        self.make_advice("ai-only")
        AdviceFactory(subject="other", advicer=self.user)
        self.assertEqual(set(self.rows_by_subject({"subject": "ai-on"})), {"ai-only"})

    def test_columns_offer_empty_choices_first(self):
        columns = {c["name"]: c for c in self.get_columns()}
        for name in AdviceAjaxDatatableView.AI_FALLBACK_COLUMNS:
            with self.subTest(column=name):
                choices = [list(c) for c in columns[name]["choices"]]
                self.assertEqual(
                    choices[:2],
                    [
                        ["__empty__", "(brak)"],
                        ["__empty_no_ai__", "(brak, bez sugestii AI)"],
                    ],
                )

    def _empty_filter_fixtures(self):
        self.make_advice("ai-only")
        self.make_advice("rejected", rejected=True)
        filled = self.make_advice(
            "filled",
            scope=self.scope,
            person_kind=self.person_kind,
            institution_kind=self.institution_kind,
        )
        filled.issues.add(self.issue_a)
        filled.area.add(self.area)
        AdviceFactory(subject="untagged", advicer=self.user)
        AdviceFactory(
            subject="empty-ai-tags",
            advicer=self.user,
            ai_assistant_tags={"scope": None, "issues": [], "area": []},
        )

    def test_filter_empty_matches_empty_field_with_or_without_ai(self):
        self._empty_filter_fixtures()
        for column in AdviceAjaxDatatableView.AI_FALLBACK_COLUMNS:
            with self.subTest(column=column):
                rows = self.rows_by_subject({column: "__empty__"})
                self.assertEqual(
                    set(rows), {"ai-only", "rejected", "untagged", "empty-ai-tags"}
                )

    def test_filter_empty_no_ai_matches_blank_cells_only(self):
        self._empty_filter_fixtures()
        for column in AdviceAjaxDatatableView.AI_FALLBACK_COLUMNS:
            with self.subTest(column=column):
                rows = self.rows_by_subject({column: "__empty_no_ai__"})
                self.assertEqual(set(rows), {"rejected", "untagged", "empty-ai-tags"})
                for row in rows.values():
                    self.assertFalse(row[column])

    def test_filter_empty_combined_with_value(self):
        self._empty_filter_fixtures()
        AdviceFactory(subject="other", advicer=self.user, scope=self.other_scope)
        rows = self.rows_by_subject({"scope_name": "__empty_no_ai__|Inny zakres"})
        self.assertEqual(set(rows), {"rejected", "untagged", "empty-ai-tags", "other"})

    def test_query_count_does_not_grow_with_rows(self):
        self.make_advice("first")
        self.get_columns()  # warm-up outside the measured block
        with CaptureQueriesContext(connection) as one_row:
            self.get_rows(searches={})
        for subject in ("second", "third", "fourth"):
            self.make_advice(subject)
        with CaptureQueriesContext(connection) as four_rows:
            self.get_rows(searches={})
        self.assertEqual(len(four_rows), len(one_row))

    def test_filter_unknown_value_matches_nothing(self):
        self.make_advice("ai-only")
        self.assertEqual(self.rows_by_subject({"scope_name": "Brak takiego"}), {})
