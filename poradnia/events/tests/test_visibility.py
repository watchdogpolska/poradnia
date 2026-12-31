from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm

from poradnia.cases.factories import CaseFactory
from poradnia.events.factories import EventFactory
from poradnia.events.models import Event
from poradnia.keys.models import Key
from poradnia.users.factories import StaffFactory, UserFactory


class EventVisibilityTestCase(TestCase):
    """An event that is not public is for the staff only, on every page."""

    def setUp(self):
        self.customer = UserFactory()
        self.staff = StaffFactory()
        self.case = CaseFactory(client=self.customer)
        assign_perm("cases.can_view", self.staff, self.case)
        assign_perm("cases.can_add_record", self.staff, self.case)
        self.time = timezone.now() + timedelta(minutes=5)
        self.public = self._event("tresc-publiczna", public=True)
        self.internal = self._event("tresc-wewnetrzna", public=False)

    def _event(self, text, **kwargs):
        return EventFactory(case=self.case, time=self.time, text=text, **kwargs)

    def _calendar(self):
        month = timezone.localtime(self.time)
        return self.client.get(
            reverse(
                "events:calendar", kwargs={"year": month.year, "month": month.month}
            )
        )

    def _ical(self, user):
        key = Key.objects.create(user=user, description="calendar")
        return self.client.get(
            reverse("events:calendar_ical"),
            {"user": user.username, "password": key.password},
        )

    def _table(self):
        url = reverse("events:events_table_ajax_data")
        columns = self.client.post(url, {"action": "initialize"}).json()["columns"]
        data = {"draw": 1, "start": 0, "length": 20, "search[value]": ""}
        for name in ("deadline", "completed", "public", "courtsession"):
            data[f"{name}_yes"] = data[f"{name}_no"] = 1
        for index, column in enumerate(columns):
            data[f"columns[{index}][name]"] = column["name"]
            data[f"columns[{index}][searchable]"] = "true"
            data[f"columns[{index}][orderable]"] = "true"
            data[f"columns[{index}][search][value]"] = ""
        return self.client.post(url, data)

    def assertPublicOnly(self, response):
        self.assertContains(response, self.public.text)
        self.assertNotContains(response, self.internal.text)

    def assertBoth(self, response):
        self.assertContains(response, self.public.text)
        self.assertContains(response, self.internal.text)

    def test_queryset(self):
        self.assertQuerySetEqual(
            Event.objects.for_user(self.customer), [self.public], ordered=False
        )
        self.assertQuerySetEqual(
            Event.objects.for_user(self.staff),
            [self.public, self.internal],
            ordered=False,
        )

    def test_calendar(self):
        self.client.force_login(self.customer)
        self.assertPublicOnly(self._calendar())
        self.client.force_login(self.staff)
        self.assertBoth(self._calendar())

    def test_ical(self):
        self.assertPublicOnly(self._ical(self.customer))
        self.assertBoth(self._ical(self.staff))

    def test_table(self):
        self.client.force_login(self.customer)
        self.assertPublicOnly(self._table())
        self.client.force_login(self.staff)
        self.assertBoth(self._table())

    def test_edit_form(self):
        internal, public = self.internal.get_edit_url(), self.public.get_edit_url()
        self.client.force_login(self.customer)
        self.assertEqual(self.client.get(internal).status_code, 403)
        self.assertEqual(self.client.post(internal).status_code, 403)
        self.assertContains(self.client.get(public), self.public.text)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(internal), self.internal.text)

    def test_calendar_escapes_text_and_case_name(self):
        self.case.name = 'Sprawa <i>"A"</i>'
        self.case.save()
        self._event('Termin "x" <i>y</i>', public=True)
        self.client.force_login(self.staff)
        response = self._calendar()
        self.assertContains(
            response, "Termin &quot;x&quot; &lt;i&gt;y&lt;/i&gt;", html=False
        )
        self.assertContains(response, "Sprawa &lt;i&gt;&quot;A&quot;&lt;/i&gt;")
        self.assertNotContains(response, "<i>")
