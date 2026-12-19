from django.urls import reverse

from .views import CourtCaseCreateView, CourtCaseForm


class MobileCourtCaseForm(CourtCaseForm):
    def save(self, commit=True):
        super().save(commit)
        return self.instance


class MobileCourtCaseCreateView(CourtCaseCreateView):
    form_class = MobileCourtCaseForm
    template_name = "mobile/court_case.html"

    def get_success_url(self):
        return reverse("mobile:case", kwargs={"pk": self.case.pk})
