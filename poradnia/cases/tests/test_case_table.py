from datetime import timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from guardian.shortcuts import assign_perm

from poradnia.advicer.factories import AdviceFactory
from poradnia.ai_assistant.models import N8nSimilarCasesRequest
from poradnia.cases.factories import CaseFactory
from poradnia.cases.models import Case
from poradnia.events.factories import EventFactory
from poradnia.letters.factories import LetterFactory
from poradnia.users.factories import StaffFactory, UserFactory

BOOLEAN_FILTERS = (
    "handled",
    "has_tag",
    "has_deadline",
    "has_ai_articles",
    "has_ai_articles_to_review",
    "has_ai_similar_cases",
    "has_ai_similar_cases_to_review",
    "has_ai_tag_suggestion",
)


class CaseTableViewTestCase(TestCase):
    def test_renders_ai_similar_cases_filters(self):
        user = StaffFactory()
        self.client.login(username=user.username, password="pass")
        resp = self.client.get(reverse("cases:table"))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "cases/case_table.html")
        for name in ("has_ai_similar_cases", "has_ai_similar_cases_to_review"):
            for choice in ("yes", "no"):
                self.assertContains(resp, f'name="check_{name}_{choice}"')
        self.assertContains(resp, "Ma podobne sprawy AI")
        self.assertContains(resp, "Podobne sprawy AI do oceny")


class CaseAjaxDatatableMixin:
    url = reverse_lazy("cases:case_table_ajax_data")

    def _get_columns(self):
        resp = self.client.post(self.url, {"action": "initialize"})
        return resp.json()["columns"]

    def _get_table_params(self, **overrides):
        data = {
            "draw": 1,
            "start": 0,
            "length": 200,
            "search[value]": "",
            "search[regex]": "false",
        }
        for status in Case.STATUS._identifier_map:
            data[f"status_{status}"] = 1
        for name in BOOLEAN_FILTERS:
            data[f"{name}_yes"] = 1
            data[f"{name}_no"] = 1
        data.update(overrides)
        for index, column in enumerate(self._get_columns()):
            data[f"columns[{index}][data]"] = column["name"]
            data[f"columns[{index}][name]"] = column["name"]
            data[f"columns[{index}][searchable]"] = "true"
            data[f"columns[{index}][orderable]"] = "true"
            data[f"columns[{index}][search][regex]"] = "false"
            data[f"columns[{index}][search][value]"] = ""
        return data

    def _get_rows(self, params):
        resp = self.client.post(self.url, params)
        self.assertEqual(resp.status_code, 200)
        return {
            int(row["DT_RowId"].removeprefix("row-")): row
            for row in resp.json()["data"]
        }

    def _get_case_pks(self, **overrides):
        return set(self._get_rows(self._get_table_params(**overrides)))


class CaseAjaxDatatableDeadlineTestCase(CaseAjaxDatatableMixin, TestCase):
    def setUp(self):
        self.customer = UserFactory()
        self.staff = StaffFactory()
        self.time = timezone.now() + timedelta(days=3)
        self.public = self._case(public=True)
        self.internal = self._case(public=False)
        self.without = CaseFactory(client=self.customer)
        for case in (self.public, self.internal, self.without):
            assign_perm("cases.can_view", self.staff, case)

    def _case(self, public):
        case = CaseFactory(client=self.customer)
        EventFactory(case=case, time=self.time, deadline=True, public=public)
        return case

    def _with_date(self):
        rows = self._get_rows(self._get_table_params())
        return {pk for pk, row in rows.items() if row["deadline_str"]}

    def test_customer_sees_only_public_deadlines(self):
        self.client.force_login(self.customer)
        self.assertEqual(self._with_date(), {self.public.pk})
        self.assertEqual(self._get_case_pks(has_deadline_no=0), {self.public.pk})
        self.assertEqual(
            self._get_case_pks(has_deadline_yes=0),
            {self.internal.pk, self.without.pk},
        )

    def test_staff_sees_all_deadlines(self):
        self.client.force_login(self.staff)
        both = {self.public.pk, self.internal.pk}
        self.assertEqual(self._with_date(), both)
        self.assertEqual(self._get_case_pks(has_deadline_no=0), both)
        self.assertEqual(self._get_case_pks(has_deadline_yes=0), {self.without.pk})


class CaseAjaxDatatableSimilarCasesFilterTestCase(CaseAjaxDatatableMixin, TestCase):
    def setUp(self):
        self.user = StaffFactory()
        assign_perm("cases.can_view", self.user)  # global: every case
        self.client.login(username=self.user.username, password="pass")
        self.without = CaseFactory()
        self.to_review = self._case_with_similar_cases()
        self.reviewed = self._case_with_similar_cases(accepted=True)

    def _case_with_similar_cases(self, accepted=False):
        case = CaseFactory()
        letter = LetterFactory(case=case, genre="ai_message_staff", status="staff")
        N8nSimilarCasesRequest.objects.create(
            request_id=f"sim-{case.pk}",
            environment="TEST",
            question="q",
            case=case,
            letter=letter,
            accepted_at=letter.created_on if accepted else None,
        )
        return case

    def test_all_checked_returns_every_case(self):
        self.assertEqual(
            self._get_case_pks(),
            {self.without.pk, self.to_review.pk, self.reviewed.pk},
        )

    def test_has_ai_similar_cases_yes_only(self):
        self.assertEqual(
            self._get_case_pks(has_ai_similar_cases_no=0),
            {self.to_review.pk, self.reviewed.pk},
        )

    def test_has_ai_similar_cases_no_only(self):
        self.assertEqual(
            self._get_case_pks(has_ai_similar_cases_yes=0), {self.without.pk}
        )

    def test_ai_similar_cases_to_review_yes_only(self):
        self.assertEqual(
            self._get_case_pks(has_ai_similar_cases_to_review_no=0),
            {self.to_review.pk},
        )

    def test_ai_similar_cases_to_review_none_checked_returns_nothing(self):
        self.assertEqual(
            self._get_case_pks(
                has_ai_similar_cases_to_review_yes=0,
                has_ai_similar_cases_to_review_no=0,
            ),
            set(),
        )


class CaseAjaxDatatableRowsTestCase(CaseAjaxDatatableMixin, TestCase):
    def _login(self, user):
        self.client.login(username=user.username, password="pass")

    def _case_with_all_columns(self, user):
        case = CaseFactory()
        AdviceFactory(case=case)
        LetterFactory(case=case, status="done")
        LetterFactory(case=case, status="staff")
        assign_perm("cases.can_view", user, case)
        for staff in (user, StaffFactory()):
            assign_perm("cases.can_add_record", staff, case)
        return case

    def test_query_count_does_not_depend_on_number_of_rows(self):
        user = StaffFactory()
        self._login(user)
        self._case_with_all_columns(user)
        params = self._get_table_params()
        with CaptureQueriesContext(connection) as one_row:
            self.assertEqual(len(self._get_rows(params)), 1)
        for _ in range(4):
            self._case_with_all_columns(user)
        with self.assertNumQueries(len(one_row)):
            self.assertEqual(len(self._get_rows(params)), 5)

    def test_staff_sees_number_of_all_letters(self):
        user = StaffFactory()
        self._login(user)
        case = self._case_with_all_columns(user)
        empty = CaseFactory()
        assign_perm("cases.can_view", user, empty)
        rows = self._get_rows(self._get_table_params())
        self.assertEqual(int(rows[case.pk]["letter_count_for_user"]), 2)
        self.assertEqual(int(rows[empty.pk]["letter_count_for_user"]), 0)

    def test_client_sees_number_of_sent_letters(self):
        user = UserFactory()
        self._login(user)
        case = self._case_with_all_columns(user)
        rows = self._get_rows(self._get_table_params())
        self.assertEqual(int(rows[case.pk]["letter_count_for_user"]), 1)

    def test_involved_staff_is_listed_once(self):
        user = StaffFactory()
        self._login(user)
        case = self._case_with_all_columns(user)
        cell = self._get_rows(self._get_table_params())[case.pk]["involved_staff"]
        self.assertEqual(cell.count("badge"), 2)
        self.assertEqual(cell.count(user.get_nicename()), 1)

    def test_deleted_advice_has_no_link(self):
        user = StaffFactory()
        self._login(user)
        case = CaseFactory()
        advice = AdviceFactory(case=case, visible=False)
        assign_perm("cases.can_view", user, case)
        cell = self._get_rows(self._get_table_params())[case.pk]["advice_subject"]
        self.assertIn(advice.subject, cell)
        self.assertNotIn("<a ", cell)
