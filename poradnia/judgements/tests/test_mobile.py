from django.test import TestCase
from django.urls import reverse

from poradnia.cases.factories import CaseFactory
from poradnia.judgements.factories import CourtFactory
from poradnia.judgements.models import CourtCase
from poradnia.users.factories import UserFactory


class MobileCaseTests(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.case = CaseFactory(client=self.user, name="Sprawa  <b>testowa</b>")
        self.client.force_login(self.user)

    def test_add_signature_returns_to_case(self):
        url = reverse("mobile:add_signature", kwargs={"case_pk": self.case.pk})
        self.assertTemplateUsed(self.client.get(url), "mobile/court_case.html")
        court = CourtFactory()
        response = self.client.post(
            url, {"court": court.pk, "signature": "II SAB/Wa 1/26"}
        )
        self.assertRedirects(
            response,
            reverse("mobile:case", kwargs={"pk": self.case.pk}),
            fetch_redirect_response=False,
        )
        self.assertTrue(
            CourtCase.objects.filter(
                case=self.case, signature="II SAB/Wa 1/26"
            ).exists()
        )
