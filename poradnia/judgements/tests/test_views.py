from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils.translation import gettext as _

from poradnia.cases.factories import CaseFactory
from poradnia.judgements.factories import CourtCaseFactory, CourtFactory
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
        self.wroclaw = CourtFactory(name="WSA Wrocław", parser_key="WSA_Wroclaw")
        self.poznan = CourtFactory(name="WSA Poznań", parser_key="WSA_Poznan")

    def _post(self, signature: str, court: object = "") -> object:
        self.login_permitted_user()
        court = getattr(court, "pk", court)
        return self.client.post(self.url, {"signature": signature, "court": court})

    def test_saves_the_signature_as_the_court_writes_it(self) -> None:
        self._post(" iv  sab/wr708/2026", self.wroclaw)
        court_case = CourtCase.objects.get()
        self.assertEqual(court_case.signature, "IV SAB/Wr 708/26")
        self.assertEqual(court_case.court, self.wroclaw)
        self.assertEqual(court_case.case, self.case)

    def test_chooses_the_court_from_the_signature(self) -> None:
        self._post("IV SAB/Wr 708/26")
        self.assertEqual(CourtCase.objects.get().court, self.wroclaw)

    def test_rejects_the_court_that_does_not_match(self) -> None:
        response = self._post("IV SAB/Wr 708/26", self.poznan)
        self.assertEqual(
            response.context["form"].errors,
            {"court": ["Sygnatura wskazuje na inny sąd: WSA Wrocław."]},
        )
        self.assertFalse(CourtCase.objects.exists())

    def test_same_signature_written_differently_is_a_duplicate(self) -> None:
        self._post("IV SAB/Wr 708/26")
        response = self._post("IV  SAB/WR 708/2026")
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(CourtCase.objects.count(), 1)

    def test_other_courts_are_not_checked(self) -> None:
        district = CourtFactory(name="Sąd Rejonowy", parser_key="")
        self._post("VIII Gz  12/26", district)
        court_case = CourtCase.objects.get()
        self.assertEqual(court_case.signature, "VIII Gz 12/26")
        self.assertEqual(court_case.court, district)

    def test_court_missing_from_the_database(self) -> None:
        self._post("III OSK 907/26")
        self.assertIsNone(CourtCase.objects.get().court)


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
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            [_("{0} deleted!").format(self.court_case)],
        )
        self.assertFalse(CourtCase.objects.filter(pk=self.court_case.pk).exists())
