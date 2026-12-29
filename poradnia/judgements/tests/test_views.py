from django.test import TestCase
from django.urls import reverse

from poradnia.cases.factories import CaseFactory
from poradnia.judgements.factories import CourtCaseFactory
from poradnia.judgements.models import CourtCase
from poradnia.users.factories import UserFactory
from poradnia.utils.tests.mixins import PermissionStatusMixin


class CaseCourtCreateViewTestCase(PermissionStatusMixin, TestCase):
    permission = ["cases.can_add_record"]

    def setUp(self):
        super().setUp()
        self.user = UserFactory(username="john")
        self.case = CaseFactory()
        self.permission_object = self.case
        self.url = reverse("judgements:create", kwargs={"case_pk": str(self.case.pk)})


class CaseCourtUpdateViewTestCase(PermissionStatusMixin, TestCase):
    permission = ["cases.can_add_record"]

    def setUp(self):
        super().setUp()
        self.user = UserFactory(username="john")
        self.court_case = CourtCaseFactory()
        self.permission_object = self.court_case.case
        self.url = reverse("judgements:update", kwargs={"pk": self.court_case.pk})


class CaseCourtDeleteViewTestCase(PermissionStatusMixin, TestCase):
    permission = ["cases.can_add_record"]

    def setUp(self):
        super().setUp()
        self.user = UserFactory(username="john")
        self.court_case = CourtCaseFactory()
        self.permission_object = self.court_case.case
        self.url = reverse("judgements:delete", kwargs={"pk": self.court_case.pk})

    def test_delete_redirects_to_case(self):
        self.login_permitted_user()
        response = self.client.post(self.url)
        self.assertRedirects(
            response,
            self.court_case.case.get_absolute_url(),
            fetch_redirect_response=False,
        )
        self.assertFalse(CourtCase.objects.filter(pk=self.court_case.pk).exists())
