import re
from datetime import timedelta
from pathlib import Path

import django
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.html import escape
from django.utils.translation import gettext
from guardian.shortcuts import assign_perm, remove_perm
from test_plus.test import TestCase

from poradnia.advicer.factories import AdviceFactory
from poradnia.ai_assistant.models import (
    N8nArticlesSearchRequest,
    N8nCaseTagsRequest,
    N8nSimilarCasesRequest,
)
from poradnia.cases.admin import CaseAdmin
from poradnia.cases.factories import (
    CaseFactory,
    CaseUserObjectPermissionFactory,
    PermissionGroupFactory,
)
from poradnia.cases.filters import StaffCaseFilter, UserCaseFilter
from poradnia.cases.forms import CaseCloseForm
from poradnia.cases.models import (
    Case,
    DeleteCaseProxy,
    PermissionGroup,
    delete_files_for_cases,
)
from poradnia.cases.views import CaseListView
from poradnia.events.factories import EventFactory
from poradnia.letters.factories import AttachmentFactory, LetterFactory
from poradnia.letters.models import Letter
from poradnia.users.factories import StaffFactory, UserFactory
from poradnia.utils.tests.mixins import AdminTestCaseMixin, PermissionStatusMixin
from poradnia.utils.ui_mode import UI_MODE_WCAG, _ui_mode_var


class CaseQuerySetTestCase(TestCase):
    def setUp(self):
        self.user = UserFactory()

    def test_for_assign_cant(self):
        self.assertFalse(
            Case.objects.for_user(self.user).filter(pk=CaseFactory().pk).exists()
        )

    def test_for_user_cant(self):
        self.assertFalse(
            Case.objects.for_user(self.user).filter(pk=CaseFactory().pk).exists()
        )

    def test_for_user_can_local_view(self):
        assign_perm("cases.can_view", self.user)
        self.assertTrue(
            Case.objects.for_user(self.user).filter(pk=CaseFactory().pk).exists()
        )

    def test_for_user_can_global_view(self):
        case = CaseFactory()
        assign_perm("cases.can_view", self.user, case)
        self.assertTrue(Case.objects.for_user(self.user).filter(pk=case.pk).exists())

    def test_for_assign_can_view_client(self):  # perm set by signal
        self.assertTrue(
            Case.objects.for_assign(self.user)
            .filter(pk=CaseFactory(created_by=self.user).pk)
            .exists()
        )

    def test_for_assign_can_view_created(self):  # perm set by signal
        self.assertTrue(
            Case.objects.for_assign(self.user)
            .filter(pk=CaseFactory(client=self.user).pk)
            .exists()
        )

    def test_for_assign_no_duplicates_with_multiple_permissions(self):
        assign_perm("cases.can_view", self.user)
        assign_perm("cases.can_assign", self.user)
        case = CaseFactory(created_by=self.user)
        self.assertEqual(1, len(Case.objects.for_assign(self.user)))

    def test_with_perm(self):
        CaseFactory.create_batch(size=25)
        with self.assertNumQueries(2):
            qs = Case.objects.with_perm().all()
            for obj in qs:
                list(obj.caseuserobjectpermission_set.all())

    def test_with_record_count(self):
        obj = CaseFactory()
        LetterFactory.create_batch(size=25, case=obj)
        self.assertEqual(
            Case.objects.filter(pk=obj.pk).with_record_count().get().record_count, 25
        )

    def test_by_involved_in(self):
        # TODO
        self.assertTrue(True)

    def test_by_msg(self):
        # TODO
        self.assertTrue(True)

    def test_order_for_user(self):
        a = repr(
            CaseFactory(
                name="CaseA",
                last_action=timezone.now() + timedelta(days=0),
                last_send=timezone.now() + timedelta(days=+1),
            )
        )
        b = repr(
            CaseFactory(
                name="CaseB",
                last_action=timezone.now() + timedelta(days=+2),
                last_send=timezone.now() + timedelta(days=-1),
            )
        )
        c = repr(
            CaseFactory(
                name="CaseC",
                last_action=timezone.now() + timedelta(days=-1),
                last_send=timezone.now() + timedelta(days=+3),
            )
        )
        user = UserFactory(is_staff=True)
        self.assertQuerySetEqual(
            [repr(obj) for obj in Case.objects.order_for_user(user, True).all()],
            [c, a, b],
        )
        self.assertQuerySetEqual(
            [repr(obj) for obj in Case.objects.order_for_user(user, False).all()],
            [b, a, c],
        )
        user = UserFactory(is_staff=False)
        self.assertQuerySetEqual(
            [repr(obj) for obj in Case.objects.order_for_user(user, True).all()],
            [b, a, c],
        )
        self.assertQuerySetEqual(
            [repr(obj) for obj in Case.objects.order_for_user(user, False).all()],
            [c, a, b],
        )


class CaseAiReviewFlagsQuerySetTestCase(TestCase):
    def setUp(self):
        self.case = CaseFactory()

    def _flags(self):
        return Case.objects.with_ai_review_flags().get(pk=self.case.pk)

    def test_no_ai_data_all_flags_false(self):
        obj = self._flags()
        self.assertFalse(obj.has_ai_articles)
        self.assertFalse(obj.has_ai_articles_to_review)
        self.assertFalse(obj.has_ai_similar_cases)
        self.assertFalse(obj.has_ai_similar_cases_to_review)
        self.assertFalse(obj.has_ai_tag_suggestion)

    def test_has_ai_articles_true_once_letter_linked(self):
        letter = LetterFactory(case=self.case, genre="ai_message_staff", status="staff")
        N8nArticlesSearchRequest.objects.create(
            request_id="req-1",
            environment="TEST",
            question="q",
            case=self.case,
            letter=letter,
        )
        obj = self._flags()
        self.assertTrue(obj.has_ai_articles)

    def test_has_ai_articles_false_without_letter(self):
        N8nArticlesSearchRequest.objects.create(
            request_id="req-2", environment="TEST", question="q", case=self.case
        )
        obj = self._flags()
        self.assertFalse(obj.has_ai_articles)

    def test_has_ai_articles_to_review_false_without_letter(self):
        # Still waiting on n8n: nothing produced yet, so nothing to review.
        N8nArticlesSearchRequest.objects.create(
            request_id="req-3", environment="TEST", question="q", case=self.case
        )
        obj = self._flags()
        self.assertFalse(obj.has_ai_articles_to_review)

    def test_has_ai_articles_to_review_true_when_undecided_with_letter(self):
        letter = LetterFactory(case=self.case, genre="ai_message_staff", status="staff")
        N8nArticlesSearchRequest.objects.create(
            request_id="req-3b",
            environment="TEST",
            question="q",
            case=self.case,
            letter=letter,
        )
        obj = self._flags()
        self.assertTrue(obj.has_ai_articles_to_review)

    def test_has_ai_articles_to_review_false_once_accepted(self):
        letter = LetterFactory(case=self.case, genre="ai_message_staff", status="staff")
        N8nArticlesSearchRequest.objects.create(
            request_id="req-4",
            environment="TEST",
            question="q",
            case=self.case,
            letter=letter,
            accepted_at=timezone.now(),
        )
        obj = self._flags()
        self.assertTrue(obj.has_ai_articles)
        self.assertFalse(obj.has_ai_articles_to_review)

    def test_mixed_requests_are_tracked_independently(self):
        accepted_letter = LetterFactory(
            case=self.case, genre="ai_message_staff", status="staff"
        )
        N8nArticlesSearchRequest.objects.create(
            request_id="req-5",
            environment="TEST",
            question="q",
            case=self.case,
            letter=accepted_letter,
            accepted_at=timezone.now(),
        )
        pending_letter = LetterFactory(
            case=self.case, genre="ai_message_staff", status="staff"
        )
        N8nArticlesSearchRequest.objects.create(
            request_id="req-6",
            environment="TEST",
            question="q",
            case=self.case,
            letter=pending_letter,
        )
        obj = self._flags()
        self.assertTrue(obj.has_ai_articles)
        self.assertTrue(obj.has_ai_articles_to_review)

    def test_has_ai_tag_suggestion_true_when_set(self):
        tags_request = N8nCaseTagsRequest.objects.create(
            request_id="tags-1", environment="TEST", question="q", case=self.case
        )
        AdviceFactory(case=self.case, ai_tags_request=tags_request)
        obj = self._flags()
        self.assertTrue(obj.has_ai_tag_suggestion)

    def test_has_ai_tag_suggestion_false_without_request(self):
        AdviceFactory(case=self.case)
        obj = self._flags()
        self.assertFalse(obj.has_ai_tag_suggestion)

    def test_similar_cases_flags_false_without_letter(self):
        N8nSimilarCasesRequest.objects.create(
            request_id="sim-1", environment="TEST", question="q", case=self.case
        )
        obj = self._flags()
        self.assertFalse(obj.has_ai_similar_cases)
        self.assertFalse(obj.has_ai_similar_cases_to_review)

    def test_similar_cases_flags_true_when_undecided_with_letter(self):
        letter = LetterFactory(case=self.case, genre="ai_message_staff", status="staff")
        N8nSimilarCasesRequest.objects.create(
            request_id="sim-2",
            environment="TEST",
            question="q",
            case=self.case,
            letter=letter,
        )
        obj = self._flags()
        self.assertTrue(obj.has_ai_similar_cases)
        self.assertTrue(obj.has_ai_similar_cases_to_review)

    def test_similar_cases_to_review_false_once_rejected(self):
        letter = LetterFactory(case=self.case, genre="ai_message_staff", status="staff")
        N8nSimilarCasesRequest.objects.create(
            request_id="sim-3",
            environment="TEST",
            question="q",
            case=self.case,
            letter=letter,
            rejected_at=timezone.now(),
        )
        obj = self._flags()
        self.assertTrue(obj.has_ai_similar_cases)
        self.assertFalse(obj.has_ai_similar_cases_to_review)


class CaseTestCase(TestCase):
    def setUp(self):
        self.object = CaseFactory()

    def test_get_edit_url(self):
        self.assertEqual(CaseFactory(pk=50).get_edit_url(), "/sprawy/sprawa-50/edytuj/")

    def test_perm_check(self):
        u1 = UserFactory()
        assign_perm("cases.can_view", u1)

        u2 = UserFactory()
        assign_perm("cases.can_view", u2, self.object)

        self.assertTrue(self.object.perm_check(u1, "can_view"))
        self.assertTrue(self.object.perm_check(u2, "can_view"))
        with self.assertRaises(PermissionDenied):
            self.object.perm_check(UserFactory(), "can_view")

    def test_has_assignees_lifecycle(self):
        user = UserFactory(is_staff=True)
        self.assertFalse(self.object.has_assignees())

        permission = CaseUserObjectPermissionFactory(
            content_object=self.object,
            permission_name="can_send_to_client",
            user=user,
        )
        self.assertTrue(self.object.has_assignees())

        permission.delete()
        self.assertFalse(self.object.has_assignees())

    def test_has_assignees_non_staff(self):
        user = UserFactory(is_staff=False)
        assign_perm("cases.can_send_to_client", user, self.object)
        self.assertFalse(self.object.has_assignees())

    def test_has_assignees_other_case(self):
        user = UserFactory(is_staff=True)
        other_object = CaseFactory()
        assign_perm("cases.can_send_to_client", user, other_object)
        self.assertFalse(self.object.has_assignees())

    def test_update_status_reopen(self):
        self.object.status = Case.STATUS.closed
        self.object.update_status(reopen=False)
        self.assertEqual(self.object.status, Case.STATUS.closed)
        self.object.update_status(reopen=True)
        self.assertEqual(self.object.status, Case.STATUS.free)

    def test_update_status_reopen_with_assignee(self):
        assign_perm("cases.can_send_to_client", UserFactory(is_staff=True), self.object)
        self.object.status = Case.STATUS.closed
        self.object.update_status(reopen=False)
        self.assertEqual(self.object.status, Case.STATUS.closed)
        self.object.update_status(reopen=True)
        self.assertEqual(self.object.status, Case.STATUS.assigned)

    def test_status_for_moderated(self):
        assign_perm("cases.can_view", UserFactory(is_staff=True), self.object)
        self.object.update_status()
        self.assertEqual(self.object.status, Case.STATUS.moderated)

    def test_update_counters_last_received_default(self):
        self.object.update_counters()
        self.assertEqual(self.object.last_received, None)

    def _make_letter(self):  # Hack for Travis
        o = LetterFactory(case=self.object, created_by__is_staff=False)
        return Letter.objects.get(pk=o.pk)

    def test_update_counters_last_received_setup(self):
        l = self._make_letter()
        self.object.update_counters()
        self.assertEqual(l.created_on, self.object.last_received)

    def test_update_counters_last_received_update(self):
        self._make_letter()
        self.object.update_counters()
        new = self._make_letter()
        self.object.update_counters()
        self.assertEqual(new.created_on, self.object.last_received)

    def test_update_counters_hide_past_deadline(self):
        EventFactory(
            time=timezone.now() - timedelta(days=5), deadline=True, case=self.object
        )
        self.object.update_counters()
        self.assertEqual(self.object.deadline, None)

    def test_update_counters_show_future_deadline(self):
        event = EventFactory(
            time=timezone.now() + timedelta(days=5), deadline=True, case=self.object
        )
        self.object.update_counters()
        self.assertEqual(self.object.deadline, event)

    def _check_file_delete(self, attachment, expected):
        p = Path(attachment.attachment.file.name)
        p2 = Path(attachment.letter.eml.file.name)
        self.assertEqual(
            p.exists(), expected, "File for attachment does not match expected state"
        )
        self.assertEqual(
            p2.exists(),
            expected,
            "File for eml of letter does not match expected state",
        )

    def test_delete_file_for_related_attachment(self):
        # Given
        attachment = AttachmentFactory()
        case = attachment.letter.case
        self._check_file_delete(attachment, True)
        # When
        case.delete()
        # Then
        self._check_file_delete(attachment, False)

    def test_bulk_delete_file_for_related_attachment(self):
        # Given
        attachment = AttachmentFactory()
        case = attachment.letter.case
        self._check_file_delete(attachment, True)
        # When
        Case.objects.filter(pk__in=[case.pk]).delete()
        # Then
        self._check_file_delete(attachment, False)

    def test_cleanup_proxy_delete_file_for_related_attachment(self):
        # The 6-year cleanup deletes through the DeleteCaseProxy admin, so the
        # delete signals arrive with the proxy class as sender. On-commit
        # callbacks are not run here, so this checks the pre_delete receiver
        # itself rather than django_cleanup.
        # Given
        attachment = AttachmentFactory()
        case = attachment.letter.case
        self._check_file_delete(attachment, True)
        # When
        DeleteCaseProxy.objects.filter(pk__in=[case.pk]).delete()
        # Then
        self._check_file_delete(attachment, False)

    def test_cleanup_proxy_bulk_delete_of_several_cases(self):
        # Several cases, each with several letters and attachments, deleted in
        # one queryset like the admin "delete selected" action does.
        attachments = []
        for _ in range(3):
            case = CaseFactory()
            for _ in range(2):
                letter = LetterFactory(case=case)
                attachments.extend(AttachmentFactory.create_batch(2, letter=letter))
        paths = [Path(a.attachment.path) for a in attachments]
        paths += {Path(a.letter.eml.path) for a in attachments}
        self.assertTrue(all(p.exists() for p in paths))
        case_pks = {a.letter.case_id for a in attachments}

        DeleteCaseProxy.objects.filter(pk__in=case_pks).delete()

        self.assertFalse(Case.objects.filter(pk__in=case_pks).exists())
        self.assertEqual([p for p in paths if p.exists()], [])

    def test_delete_files_for_cases_does_not_write_rows(self):
        # Removing the files must not save the Attachment/Letter rows: they are
        # deleted with the case, and when another request already deleted them
        # the save fell back to an INSERT that failed on the letter FK.
        attachment = AttachmentFactory()
        case = attachment.letter.case
        paths = [Path(attachment.attachment.path), Path(attachment.letter.eml.path)]

        with self.assertNumQueries(2):  # the two SELECTs, no UPDATE/INSERT
            delete_files_for_cases([case])

        self.assertEqual([p for p in paths if p.exists()], [])
        attachment.refresh_from_db()
        self.assertTrue(attachment.attachment.name)


class CaseRenderStatusTestCase(TestCase):
    """render_status()'s normal-mode output must stay byte-identical
    (see logs/wcag/plan/ui-mode-design.md §6); the WCAG-mode branch adds a
    visually-hidden text alternative for the otherwise icon-only status."""

    def setUp(self):
        self.object = CaseFactory(status=Case.STATUS.free)

    def tearDown(self):
        _ui_mode_var.set("normal")

    def test_normal_mode_unchanged(self):
        self.assertEqual(
            self.object.render_status(),
            f'<span class="{Case.STATUS_STYLE["0"]}"></span>',
        )

    def test_wcag_mode_adds_visible_text_alternative(self):
        _ui_mode_var.set(UI_MODE_WCAG)
        html = self.object.render_status()
        self.assertIn(
            f'<span class="{Case.STATUS_STYLE["0"]}" aria-hidden="true"></span>', html
        )
        self.assertIn(
            f'<span class="visually-hidden">{self.object.get_status_display()}</span>',
            html,
        )


class CaseUserObjectPermissionTestCase(TestCase):
    def case_with_assignees(
        self, case_status, staff_assignees=0, non_staff_assignees=0
    ):
        """
        Build a case with a given set of assignees and set its status afterwards.

        Will throw if provided params result in a volatile case, i.e. one that might change its status on the first `update_status` call. Such cases are not feasible for testing status restoration.
        """
        perm_id = "cases.can_send_to_client"
        case = CaseFactory()
        for i in range(staff_assignees):
            assign_perm(perm_id, UserFactory(is_staff=True), case)

        for i in range(non_staff_assignees):
            assign_perm(perm_id, UserFactory(is_staff=False), case)

        case.status = case_status
        case.save()

        # Check if the status is valid, i.e. didn't change on the status update after making no changes.
        case.update_status()
        if case.status != case_status:
            raise Exception(
                f"Invalid case specified. Status changed to {case.status} after first update. Expected {case_status}."
            )

        return case

    def test_updates_status(self):
        """
        Test that granting the permission sets the correct case status.
        """
        user_non_staff = UserFactory(is_staff=False)
        user_staff = UserFactory(is_staff=True)

        data = [
            {
                "case": self.case_with_assignees(
                    Case.STATUS.free, staff_assignees=0, non_staff_assignees=0
                ),
                "user": user_staff,
                "expected_status": Case.STATUS.assigned,
            },
            {
                "case": self.case_with_assignees(
                    Case.STATUS.free, staff_assignees=0, non_staff_assignees=0
                ),
                "user": user_non_staff,
                "expected_status": Case.STATUS.free,
            },
            {
                "case": self.case_with_assignees(
                    Case.STATUS.free, staff_assignees=0, non_staff_assignees=1
                ),
                "user": user_staff,
                "expected_status": Case.STATUS.assigned,
            },
            {
                "case": self.case_with_assignees(
                    Case.STATUS.assigned, staff_assignees=1, non_staff_assignees=0
                ),
                "user": user_staff,
                "expected_status": Case.STATUS.assigned,
            },
            {
                "case": self.case_with_assignees(
                    Case.STATUS.closed, staff_assignees=0, non_staff_assignees=0
                ),
                "user": user_staff,
                "expected_status": Case.STATUS.closed,
            },
            {
                "case": self.case_with_assignees(
                    Case.STATUS.closed, staff_assignees=0, non_staff_assignees=0
                ),
                "user": user_non_staff,
                "expected_status": Case.STATUS.closed,
            },
        ]

        for i, datum in enumerate(data):
            with self.subTest(i=i):
                case = datum["case"]
                user = datum["user"]
                expected_status = datum["expected_status"]

                status_before = case.status

                assign_perm("cases.can_send_to_client", user, case)
                self.assertEqual(
                    case.status, expected_status, "Status not set to expected value."
                )

                remove_perm("cases.can_send_to_client", user, case)

                # Manually update status, as `remove_perm` doesn't trigger the `delete` logic.
                case.update_status(save=True)
                case.refresh_from_db()

                self.assertEqual(case.status, status_before, "Status not restored.")


class CaseDetailViewTestCase(TestCase):
    def setUp(self):
        self.object = CaseFactory()
        self.client.login(username=self.object.created_by.username, password="pass")

    def test_can_view(self):
        self.client.get(self.object.get_absolute_url())

    def _add_involved(self):
        user = StaffFactory()
        assign_perm("can_view", user, self.object)
        assign_perm("can_send_to_client", user, self.object)
        return user

    def test_shows_permissions_of_involved_people(self):
        self._set_staff(True)
        self._add_involved()
        names = sorted(
            gettext(name)
            for name in Permission.objects.filter(
                content_type__app_label="cases",
                codename__in=["can_view", "can_send_to_client"],
            ).values_list("name", flat=True)
        )
        resp = self.client.get(self.object.get_absolute_url())
        self.assertContains(resp, f'title="{", ".join(names)}"')

    def test_involved_people_are_in_separate_lines(self):
        assign_perm("can_view", self.object.created_by, self.object)
        self._add_involved()
        resp = self.client.get(self.object.get_absolute_url())
        self.assertNotContains(resp, "/uprawnienia/")
        people = resp.content.decode().split('class="btn-tooltip"')
        self.assertEqual(len(people), 3)
        self.assertIn("<br>", people[1])

    def test_query_count_does_not_depend_on_number_of_involved_people(self):
        self._set_staff(True)
        self._add_involved()
        url = self.object.get_absolute_url()
        self.client.get(url)  # fill the caches
        with CaptureQueriesContext(connection) as one_person:
            self.client.get(url)
        for _ in range(4):
            self._add_involved()
        with self.assertNumQueries(len(one_person)):
            self.client.get(url)

    def test_query_count_does_not_depend_on_number_of_permission_groups(self):
        self._set_staff(True)
        url = self.object.get_absolute_url()
        self.client.get(url)
        with CaptureQueriesContext(connection) as before:
            self.client.get(url)
        PermissionGroupFactory.create_batch(3)
        with self.assertNumQueries(len(before)):
            self.client.get(url)

    def test_display_letter(self):
        obj = LetterFactory(case=self.object)
        resp = self.client.get(self.object.get_absolute_url())
        self.assertContains(resp, obj.name)

    def test_hide_internal_letter(self):
        obj = LetterFactory(case=self.object, status="staff")
        obj2 = LetterFactory(case=self.object, status="done")
        self.object.created_by.is_staff = False
        self.object.created_by.save()
        resp = self.client.get(self.object.get_absolute_url())
        self.assertNotContains(resp, obj.name)
        self.assertContains(resp, obj2.name)

    def _set_staff(self, is_staff):
        self.object.created_by.is_staff = is_staff
        self.object.created_by.save()

    def _summary_url(self):
        return reverse("cases:advice_summary_modal", kwargs={"pk": self.object.pk})

    def test_advice_summary_button_for_staff(self):
        self._set_staff(True)
        AdviceFactory(case=self.object, summary="Summary-X")
        resp = self.client.get(self.object.get_absolute_url())
        self.assertContains(resp, f'data-advice-summary-url="{self._summary_url()}"')
        # Content is fetched on click, not rendered into the page.
        self.assertNotContains(resp, "Summary-X")

    def test_advice_summary_button_hidden_without_advice(self):
        self._set_staff(True)
        resp = self.client.get(self.object.get_absolute_url())
        self.assertNotContains(resp, 'data-advice-summary-url="')

    def test_advice_tags_link_for_staff(self):
        self._set_staff(True)
        advice = AdviceFactory(case=self.object, subject="Tags-X")
        resp = self.client.get(self.object.get_absolute_url())
        self.assertContains(resp, f'<a href="{advice.get_absolute_url()}">Tags-X</a>')

    def test_deleted_advice_tags_not_linked(self):
        # AdviceDetail 404s on soft-deleted advice; show it as plain text.
        self._set_staff(True)
        advice = AdviceFactory(case=self.object, subject="Tags-Y", visible=False)
        resp = self.client.get(self.object.get_absolute_url())
        self.assertContains(resp, "Tags-Y")
        self.assertContains(resp, "(usunięta)")
        self.assertNotContains(resp, f'href="{advice.get_absolute_url()}"')

    def test_advice_summary_button_hidden_for_client(self):
        self._set_staff(False)
        AdviceFactory(case=self.object)
        resp = self.client.get(self.object.get_absolute_url())
        self.assertNotContains(resp, 'data-advice-summary-url="')


class CaseAdviceSummaryModalViewTestCase(TestCase):
    def setUp(self):
        self.case = CaseFactory()
        self.user = self.case.created_by
        self.user.is_staff = True
        self.user.save()
        self.client.login(username=self.user.username, password="pass")
        self.url = reverse("cases:advice_summary_modal", kwargs={"pk": self.case.pk})

    def test_shows_subject_and_summary(self):
        AdviceFactory(case=self.case, subject="Subj-X", summary="Summary-X")
        resp = self.client.get(self.url)
        self.assertContains(resp, 'id="adviceSummaryModal"')
        self.assertContains(resp, "Subj-X")
        self.assertContains(resp, "Summary-X")

    def test_falls_back_to_ai_values(self):
        AdviceFactory(
            case=self.case,
            subject="",
            summary="",
            ai_assistant_tags={"subject": "AI-Subj", "summary": "AI-Summary"},
        )
        resp = self.client.get(self.url)
        self.assertContains(resp, "AI-Subj")
        self.assertContains(resp, "AI-Summary")

    def test_human_values_win_over_ai(self):
        AdviceFactory(
            case=self.case,
            subject="Subj-X",
            summary="Summary-X",
            ai_assistant_tags={"subject": "AI-Subj", "summary": "AI-Summary"},
        )
        resp = self.client.get(self.url)
        self.assertNotContains(resp, "AI-Subj")
        self.assertNotContains(resp, "AI-Summary")

    def test_404_without_advice(self):
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_403_for_client(self):
        AdviceFactory(case=self.case, summary="Summary-X")
        self.user.is_staff = False
        self.user.save()
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 403)
        self.assertNotContains(resp, "Summary-X", status_code=403)

    def test_403_for_staff_without_case_access(self):
        AdviceFactory(case=self.case, summary="Summary-X")
        other = UserFactory(is_staff=True)
        self.client.login(username=other.username, password="pass")
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 403)
        self.assertNotContains(resp, "Summary-X", status_code=403)


class CaseRenderCaseLinkTestCase(TestCase):
    def setUp(self):
        self.case = CaseFactory()
        AdviceFactory(case=self.case)

    def test_button_for_staff(self):
        html = self.case.render_case_link(UserFactory(is_staff=True))
        self.assertIn("data-advice-summary-url", html)

    def test_no_button_for_client_or_without_user(self):
        self.assertNotIn(
            "data-advice-summary-url", self.case.render_case_link(UserFactory())
        )
        self.assertNotIn("data-advice-summary-url", self.case.render_case_link())

    def test_no_button_without_advice(self):
        html = CaseFactory().render_case_link(UserFactory(is_staff=True))
        self.assertNotIn("data-advice-summary-url", html)


class StaffCaseFilterTestCase(TestCase):
    def get_filter(self, *args, **kwargs):
        return StaffCaseFilter(queryset=Case.objects.all(), *args, **kwargs)

    def get_permission_filter_qs(self, user, **kwargs):
        admin = UserFactory(is_staff=True, is_superuser=True)
        return self.get_filter(user=admin, data={"permission": user.pk}).qs.filter(
            **kwargs
        )

    def test_permission_filter(self):
        obj = CaseFactory()
        self.assertFalse(
            self.get_permission_filter_qs(
                user=UserFactory(is_staff=True), pk=obj.pk
            ).exists()
        )
        user = UserFactory(is_staff=True)
        assign_perm("cases.can_view", user, obj)
        self.assertTrue(self.get_permission_filter_qs(user=user, pk=obj.pk).exists())

    def test_form_fields(self):
        su_user = UserFactory(is_staff=True, is_superuser=True)
        self.assertCountEqual(
            self.get_filter(user=su_user).form.fields.keys(),
            [
                "status",
                "handled",
                "id",
                "client",
                "name",
                "has_project",
                "permission",
                "has_advice",
                "o",
            ],
        )
        self.assertCountEqual(
            self.get_filter(user=UserFactory(is_staff=True)).form.fields.keys(),
            [
                "status",
                "handled",
                "id",
                "client",
                "name",
                "has_project",
                "permission",
                "has_advice",
                "o",
            ],
        )


class UserCaseFilterTestCase(TestCase):
    def test_cases_with_the_same_date_have_a_fixed_order(self) -> None:
        cases = [CaseFactory() for _ in range(3)]
        Case.objects.update(last_send=timezone.now())
        result = UserCaseFilter(queryset=Case.objects.all()).qs
        self.assertEqual(list(result), cases[::-1])


class CaseListViewTestCase(TestCase):
    url = reverse_lazy("cases:list")

    def setUp(self):
        self.user = UserFactory(username="john")
        self.case = CaseFactory()

    def _test_filtersetclass(self, expect, user):
        self.factory = RequestFactory()
        req = self.factory.get("/")
        req.user = user
        view = CaseListView.as_view()
        resp = view(req)
        view_for_req = resp.context_data["view"]
        self.assertEqual(view_for_req.get_filterset_class() == StaffCaseFilter, expect)

    def test_filtersetclass_for_staff(self):
        self._test_filtersetclass(True, UserFactory(is_staff=True))
        self._test_filtersetclass(False, UserFactory(is_staff=False))

    def test_hide_cases_without_permission(self):
        self.assertTrue(self.client.login(username="john", password="pass"))

        resp = self.client.get(self.url)

        self.assertNotContains(resp, self.case)

    def test_show_cases_with_global_permission(self):
        assign_perm("cases.can_view", self.user)

        self.assertTrue(self.client.login(username="john", password="pass"))

        resp = self.client.get(self.url)

        self.assertContains(resp, self.case)

    def test_respect_local_can_view_permission(self):
        assign_perm("can_view", self.user, self.case)

        self.assertTrue(self.client.login(username="john", password="pass"))

        resp = self.client.get(self.url)

        self.assertContains(resp, self.case)


class CaseAdminTestCase(AdminTestCaseMixin, TestCase):
    user_factory_cls = UserFactory
    factory_cls = CaseFactory
    model = Case

    def setUp(self):
        self.site = AdminSite()
        super().setUp()

    def assertIsValid(
        self, model_admin, model
    ):  # See django/tests/modeladmin/tests.py#L602
        admin_obj = model_admin(model, self.site)
        errors = admin_obj.check()
        expected = []
        self.assertEqual(errors, expected)

    def test_is_valid(self):
        self.assertIsValid(CaseAdmin, Case)

    def test_record_count(self):
        case = CaseFactory()
        LetterFactory.create_batch(size=25, case=case)
        admin_obj = CaseAdmin(Case, AdminSite())
        request = RequestFactory().get(reverse_lazy("admin:cases_case_changelist"))
        request.user = UserFactory(is_staff=True, is_superuser=True)
        qs = admin_obj.get_queryset(request)
        obj = qs.get(pk=case.pk)
        self.assertTrue(hasattr(obj, "record_count"))
        self.assertEqual(admin_obj.record_count(obj), 25)


class CaseCloseViewTestCase(PermissionStatusMixin, TestCase):
    permission = ["cases.can_close_case"]

    def setUp(self):
        self.user = UserFactory(username="john", password="pass")
        self.object = self.permission_object = CaseFactory()
        self.url = self.object.get_close_url()

    def test_close_case(self):
        self.login_permitted_user()
        resp = self.client.post(self.url, {"notify": True}, follow=True)
        self.object.refresh_from_db()
        self.assertEqual(self.object.status, Case.STATUS.closed)


class CaseReopenViewTestCase(TestCase):
    def setUp(self):
        self.case = CaseFactory(status=Case.STATUS.closed)
        self.url = reverse("cases:reopen", args=[self.case.pk])
        self.user = UserFactory(is_staff=True)
        self.client.force_login(self.user)

    def test_staff_can_close_and_reopen_without_editing(self):
        assign_perm("cases.can_view", self.user, self.case)
        assign_perm("cases.can_close_case", self.user, self.case)
        self.case.status = Case.STATUS.moderated
        self.case.save()

        closed = self.client.post(self.case.get_close_url(), follow=True)
        self.assertContains(closed, f'action="{self.url}"')
        # The Reopen button sits in the toolbar row (a direct .btn child, so
        # it floats next to the others) and submits the form via form=.
        self.assertContains(closed, 'id="case-reopen-form"', count=1)
        self.assertContains(
            closed, 'type="submit" form="case-reopen-form" class="btn btn-default"'
        )
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.closed)

        original_name = self.case.name
        data = {"name": "Changed subject", "status": Case.STATUS.free}
        reopened = self.client.post(self.url, data, follow=True)
        self.assertRedirects(reopened, self.case.get_absolute_url())
        self.assertNotContains(reopened, f'action="{self.url}"')
        self.assertEqual(
            [str(m) for m in reopened.context["messages"]],
            [f'Pomyślnie otwarto ponownie "{original_name}”.'],
        )
        self.assertEqual(
            self.client.post(self.case.get_edit_url(), data).status_code, 403
        )
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.moderated)
        self.assertEqual(self.case.name, original_name)
        self.assertEqual(len(mail.outbox), 0)

    def test_global_view_and_local_close_restore_assigned_status(self):
        assign_perm("cases.can_view", self.user)
        assign_perm("cases.can_close_case", self.user, self.case)
        assign_perm("cases.can_send_to_client", UserFactory(is_staff=True), self.case)

        self.assertRedirects(self.client.post(self.url), self.case.get_absolute_url())
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.assigned)
        self.assertEqual(self.case.modified_by, self.user)

    def test_reopen_without_team_releases_the_case(self):
        # Same rule as a client letter reopening a closed case: with no staff
        # holding a per-user permission the case goes back to the free pool.
        # Known limitation: has_team() ignores group-only grants, so such a
        # case is released too.
        group = Group.objects.create(name="Case team")
        self.user.groups.add(group)
        assign_perm("cases.can_view", group, self.case)
        assign_perm("cases.can_close_case", group, self.case)

        self.assertRedirects(self.client.post(self.url), self.case.get_absolute_url())
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.free)

    def test_close_permission_without_case_access(self):
        assign_perm("cases.can_close_case", self.user, self.case)
        response = self.client.post(self.url)
        self.assertNotContains(response, self.case.name, status_code=404)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.closed)

    def test_global_or_other_case_close_permission_does_not_apply(self):
        assign_perm("cases.can_view", self.user, self.case)
        assign_perm("cases.can_close_case", self.user)
        assign_perm("cases.can_close_case", self.user, CaseFactory())
        self.assert_reopen_denied()

    def test_client_cannot_reopen_even_with_close_permission(self):
        assign_perm("cases.can_close_case", self.case.client, self.case)
        self.client.force_login(self.case.client)
        self.assert_reopen_denied()

    def assert_reopen_denied(self):
        detail = self.client.get(self.case.get_absolute_url())
        self.assertNotContains(detail, f'action="{self.url}"')
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.closed)

    def test_stale_post_does_not_change_an_open_case(self):
        assign_perm("cases.can_view", self.user, self.case)
        assign_perm("cases.can_close_case", self.user, self.case)
        self.case.status = Case.STATUS.free
        self.case.save()
        modified = self.case.modified_on

        response = self.client.post(self.url, follow=True)
        self.assertRedirects(response, self.case.get_absolute_url())
        self.assertEqual(list(response.context["messages"]), [])
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.free)
        self.assertEqual(self.case.modified_on, modified)

    def test_reopen_on_an_open_case_is_a_no_op(self):
        # The view only calls reopen() on closed cases, so call it directly
        # to cover the model's own guard.
        self.case.status = Case.STATUS.free
        self.case.save()
        modified_by, modified_on = self.case.modified_by, self.case.modified_on

        self.case.reopen(actor=self.user)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, Case.STATUS.free)
        self.assertEqual(self.case.modified_by, modified_by)
        self.assertEqual(self.case.modified_on, modified_on)


# user notification skipped, so skipping the test, code left for potential future use
# class CaseCloseFormTestCase(TestCase):
#     form = CaseCloseForm

#     def setUp(self):
#         self.user = UserFactory()
#         self.object = CaseFactory()

#     def test_close_notify(self):
#         self.form({"notify": False}, user=self.user, instance=self.object).save()
#         self.assertEqual(len(mail.outbox), 0)
#         self.form({"notify": True}, user=self.user, instance=self.object).save()
#         self.assertEqual(len(mail.outbox), 1)


class UserPermissionCreateViewTestCase(PermissionStatusMixin, TestCase):
    permission = ["cases.can_manage_permission", "cases.can_assign"]

    def setUp(self):
        self.user = UserFactory(username="john", password="pass")
        self.user_with_permission = UserFactory()
        self.permission_object = None  # use global perms
        self.object = CaseFactory()
        self.url = reverse("cases:permission_add", kwargs={"pk": self.object.pk})

    def test_view_loads_correctly(self):
        self.login_permitted_user()
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.object.name)

    def test_invalid_user_used(self):
        self.login_permitted_user()
        resp = self.client.post(
            self.url,
            data={"users": [self.user_with_permission.pk], "permissions": ["can_view"]},
        )
        self.assertEqual(resp.status_code, 200)

    def test_valid_user_used(self):
        self.login_permitted_user()
        assign_perm("users.can_view_other", self.user)
        resp = self.client.post(
            self.url,
            data={"users": [self.user_with_permission.pk], "permissions": ["can_view"]},
        )
        self.assertEqual(resp.status_code, 302)


class CaseGroupPermissionViewTestCase(PermissionStatusMixin, TestCase):
    permission = ["cases.can_manage_permission", "cases.can_assign"]

    def setUp(self):
        self.user = UserFactory(username="john")
        self.user_with_permission = UserFactory(is_staff=True)
        self.object = CaseFactory()
        self.url = reverse("cases:permission_grant", kwargs={"pk": self.object.pk})

    def test_view_loads_correctly(self):
        self.login_permitted_user()
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.object.name)

    def test_assign_permission(self):
        self.login_permitted_user()
        self.assertFalse(
            self.user_with_permission.has_perm("can_send_to_client", self.object)
        )

        pg = PermissionGroupFactory(permissions=("can_send_to_client",))
        resp = self.client.post(
            self.url, data={"user": self.user_with_permission.pk, "group": pg.pk}
        )
        self.assertEqual(resp.status_code, 302)

        self.assertTrue(
            self.user_with_permission.has_perm("cases.can_send_to_client", self.object)
        )

    def test_remove_existing_perm(self):
        self.login_permitted_user()
        assign_perm("cases.can_view", self.user_with_permission, self.object)
        pg = PermissionGroupFactory(permissions=("can_send_to_client",))
        resp = self.client.post(
            self.url, data={"user": self.user_with_permission.pk, "group": pg.pk}
        )
        self.assertEqual(resp.status_code, 302)

        self.assertTrue(
            self.user_with_permission.has_perm("cases.can_send_to_client", self.object)
        )
        self.assertFalse(
            self.user_with_permission.has_perm("cases.can_view", self.object)
        )


class PermissionGroupAdminTestCase(AdminTestCaseMixin, TestCase):
    user_factory_cls = UserFactory
    factory_cls = PermissionGroupFactory
    model = PermissionGroup


class UserPermissionRemoveViewTestCase(PermissionStatusMixin, TestCase):
    permission = ["cases.can_manage_permission"]

    def setUp(self):
        self.subject_user = UserFactory()
        self.user = UserFactory(username="john")
        self.object = CaseFactory()

    def get_url(self):
        return reverse(
            "cases:permission_remove",
            kwargs={"pk": self.object.pk, "username": self.subject_user.username},
        )


class CaseMergeViewTestCase(PermissionStatusMixin, TestCase):
    permission = ["cases.can_merge_case", "cases.can_view"]

    def setUp(self):
        self.user = UserFactory(username="john")
        self.permission_object = self.object = CaseFactory()

    def get_url(self):
        return reverse("cases:merge", kwargs={"pk": self.object.pk})

    def test_merge_move_letter(self):
        self.login_permitted_user()
        letter = LetterFactory(case=self.object)
        target = CaseFactory()
        assign_perm("cases.can_view", self.user, target)
        resp = self.client.post(self.get_url(), {"target": target.pk})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Case.objects.get(pk=self.object.pk).status, Case.STATUS.closed)
        self.assertEqual(Letter.objects.get(pk=letter.pk).case, target)
        self.assertContains(self.client.get(letter.get_absolute_url()), target.name)


class CaseAutocompleteViewTestCase(PermissionStatusMixin, TestCase):
    status_anonymous = 200
    status_no_permission = 200
    permission = ["cases.can_view"]

    def setUp(self):
        self.user = UserFactory(username="john")
        self.permission_object = self.object = CaseFactory()

    def get_url(self):
        return reverse("cases:autocomplete")

    def test_staff_user_with_permission_can_search_by_pk(self):
        self.login_permitted_user()
        resp = self.get_check_200(self.get_url(), data={"q": self.object.pk})
        results = re.findall(r'<div data-value="[^"]*">(.*?)</div>', resp.text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0], escape(str(self.object)))

    def test_staff_user_with_permission_can_search_by_pk_like(self):
        self.login_permitted_user()
        resp = self.get_check_200(self.get_url(), data={"q": f"#{self.object.pk}"})
        results = re.findall(r'<div data-value="[^"]*">(.*?)</div>', resp.text)
        self.assertEqual(len(results), 0)

    def test_staff_user_with_permission_can_search_by_name(self):
        self.object = self.permission_object = CaseFactory(name="abcd")
        self.login_permitted_user()
        resp = self.get_check_200(self.get_url(), data={"q": "abcd"})
        results = re.findall(r'<div data-value="[^"]*">(.*?)</div>', resp.text)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0], escape(str(self.object)))
