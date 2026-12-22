from datetime import timedelta
from unittest import mock

from django.core import mail
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from guardian.shortcuts import assign_perm, remove_perm

from poradnia.cases.factories import CaseFactory
from poradnia.cases.models import Case
from poradnia.events.factories import EventFactory
from poradnia.judgements.factories import CourtCaseFactory, CourtFactory
from poradnia.judgements.models import CourtCase
from poradnia.letters.factories import AttachmentFactory, LetterFactory
from poradnia.letters.models import Letter
from poradnia.mcp import tools
from poradnia.mcp.tests.base import McpTestCase
from poradnia.users.factories import StaffFactory


class ReadToolsTestCase(McpTestCase):
    def setUp(self):
        super().setUp()
        self.case = CaseFactory(client=self.user, name="Wniosek do gminy")
        self.other_case = CaseFactory(name="Cudza sprawa")
        self.staff = StaffFactory()

    def test_list_cases_only_own(self):
        result = self.call("list_cases")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["cases"][0]["id"], self.case.pk)
        self.assertEqual(
            result["cases"][0]["url"],
            f"http://testserver{self.case.get_absolute_url()}",
        )

    def test_list_cases_filters(self):
        closed = CaseFactory(client=self.user, name="Stara", status=Case.STATUS.closed)
        by_status = {
            status: [c["id"] for c in self.call("list_cases", status=status)["cases"]]
            for status in ("open", "closed", "all")
        }
        self.assertEqual(by_status["open"], [self.case.pk])
        self.assertEqual(by_status["closed"], [closed.pk])
        self.assertEqual(by_status["all"], [closed.pk, self.case.pk])
        self.assertEqual(self.call("list_cases", query="gmin")["total"], 1)
        page = self.call("list_cases", limit=1, offset=1)
        self.assertEqual([c["id"] for c in page["cases"]], [self.case.pk])

    def test_list_cases_statuses(self):
        for name in ("free", "moderated", "assigned", "closed"):
            Case.objects.filter(pk=self.case.pk).update(
                status=getattr(Case.STATUS, name)
            )
            with self.subTest(name):
                (case,) = self.call("list_cases", status=name)["cases"]
                self.assertEqual((case["id"], case["status"]), (self.case.pk, name))
                other = "free" if name == "closed" else "closed"
                self.assertEqual(self.call("list_cases", status=other)["total"], 0)

    def test_foreign_objects_look_like_missing_ones(self):
        letter = LetterFactory(case=self.other_case)
        attachment = AttachmentFactory(letter=letter, text_content="cudze")
        for name, key, pk in (
            ("get_case", "case_id", self.other_case.pk),
            ("list_events", "case_id", self.other_case.pk),
            ("get_letter", "letter_id", letter.pk),
            ("get_attachment_text", "attachment_id", attachment.pk),
        ):
            with self.subTest(name):
                self.assertEqual(
                    self.call_error(name, **{key: pk}),
                    self.call_error(name, **{key: 99999999}),
                )

    def test_team_only_content_is_hidden(self):
        draft = LetterFactory(
            case=self.case, created_by=self.staff, status="staff", text="szkic"
        )
        attachment = AttachmentFactory(letter=draft, text_content="szkic")
        EventFactory(case=self.case, public=False, text="wewnętrzne")
        CourtCaseFactory(case=self.case)
        result = self.call("get_case", case_id=self.case.pk)
        self.assertEqual(result["total_records"], 0)
        self.assertEqual(result["records"], [])
        self.assertEqual(self.call("list_events", include_past=True)["total"], 0)
        self.call_error("get_letter", letter_id=draft.pk)
        self.call_error("get_attachment_text", attachment_id=attachment.pk)

    def test_get_case(self):
        first = LetterFactory(case=self.case, created_by=self.user, text="Pytanie")
        answer = LetterFactory(
            case=self.case, created_by=self.staff, text="Odpowiedź", signature="Jan"
        )
        attachment = AttachmentFactory(letter=answer, text_content="tekst pliku")
        event = EventFactory(case=self.case, public=True)
        result = self.call("get_case", case_id=self.case.pk)
        self.assertEqual(
            [(r["type"], r["id"]) for r in result["records"]],
            [("event", event.pk), ("letter", answer.pk), ("letter", first.pk)],
        )
        letter = result["records"][1]
        self.assertTrue(letter["from_team"])
        self.assertEqual(letter["text"], "Odpowiedź\n\nJan")
        self.assertEqual(letter["attachments"][0]["id"], attachment.pk)
        self.assertTrue(letter["attachments"][0]["has_text"])
        self.assertTrue(result["can_add_letters"])

    def test_get_case_query_count_does_not_grow(self):
        def count_queries():
            with CaptureQueriesContext(connection) as context:
                self.call("get_case", case_id=self.case.pk)
            return len(context)

        AttachmentFactory(letter=LetterFactory(case=self.case))
        first = count_queries()
        for _index in range(3):
            AttachmentFactory(letter=LetterFactory(case=self.case))
        self.assertEqual(count_queries(), first)

    def test_long_letter_is_read_in_parts(self):
        text = "a" * tools.CHUNK_LENGTH + "koniec"
        letter = LetterFactory(case=self.case, text=text, signature="")
        record = self.call("get_case", case_id=self.case.pk)["records"][0]
        self.assertTrue(record["truncated"])
        self.assertEqual(len(record["text"]), tools.PREVIEW_LENGTH)
        part = self.call("get_letter", letter_id=letter.pk)
        self.assertEqual(part["next_offset"], tools.CHUNK_LENGTH)
        part = self.call("get_letter", letter_id=letter.pk, offset=part["next_offset"])
        self.assertEqual((part["text"], part["next_offset"]), ("koniec", None))

    def test_html_letter_keeps_paragraphs_without_scripts_and_images(self):
        letter = LetterFactory(
            case=self.case,
            text="pierwszydrugi",
            html="<p>pierwszy</p><p>drugi</p><script>alert(1)</script>"
            '<img src="data:image/png;base64,AAAA">',
        )
        text = self.call("get_letter", letter_id=letter.pk)["text"]
        self.assertTrue(text.startswith("pierwszy\n\ndrugi"), text)
        self.assertNotIn("AAAA", text)
        self.assertNotIn("<script", text)

    def test_attachment_text(self):
        letter = LetterFactory(case=self.case)
        with_text = AttachmentFactory(letter=letter, text_content="treść")
        without_text = AttachmentFactory(letter=letter)
        result = self.call("get_attachment_text", attachment_id=with_text.pk)
        self.assertEqual(result["text"], "treść")
        self.assertIn(
            "get_attachment_link",
            self.call_error("get_attachment_text", attachment_id=without_text.pk),
        )

    def test_list_events(self):
        now = timezone.now()
        past = EventFactory(case=self.case, public=True, time=now - timedelta(days=1))
        future = EventFactory(case=self.case, public=True, time=now + timedelta(days=1))
        EventFactory(case=self.other_case, public=True, time=now + timedelta(days=1))
        self.assertEqual(
            [e["id"] for e in self.call("list_events")["events"]], [future.pk]
        )
        events = self.call("list_events", case_id=self.case.pk, include_past=True)
        self.assertEqual([e["id"] for e in events["events"]], [past.pk, future.pk])

    def test_list_courts(self):
        court = CourtFactory(name="WSA w Warszawie")
        CourtFactory(name="WSA w Warszawie dawny", active=False)
        self.assertEqual(
            self.call("list_courts", query="warszaw")["courts"],
            [{"id": court.pk, "name": court.name}],
        )


class WriteToolsTestCase(McpTestCase):
    def setUp(self):
        super().setUp()
        self.case = CaseFactory(client=self.user, handled=True)
        mail.outbox.clear()

    @override_settings(TURNSTILE_ENABLE=True)
    def test_create_case(self):
        with (
            mock.patch(
                "poradnia.cases.tasks.process_new_case_pipeline_task.delay"
            ) as pipeline,
            self.captureOnCommitCallbacks(execute=True),
        ):
            result = self.call("create_case", subject="Gmina X", text="Opis\n\nsprawy")
        case = Case.objects.get(pk=result["id"])
        letter = Letter.objects.get(case=case)
        self.assertEqual((case.client, case.created_by), (self.user, self.user))
        self.assertEqual(case.name, "Gmina X")
        self.assertEqual((letter.genre, letter.status), ("mail", "done"))
        self.assertEqual(letter.text, "Opis\n\nsprawy")
        self.assertTrue(self.user.has_perm("cases.can_add_record", case))
        pipeline.assert_called_once_with(case.pk, letter.pk)
        self.assertIn([self.user.email], [message.to for message in mail.outbox])

    def test_repeated_create_case(self):
        first = self.call("create_case", subject="Gmina X", text="Opis")
        sent = len(mail.outbox)
        second = self.call("create_case", subject="Gmina X", text="Opis")
        self.assertEqual(first["id"], second["id"])
        self.assertTrue(second["already_reported"])
        self.assertEqual(len(mail.outbox), sent)

    def test_add_letter(self):
        text = "Dzień dobry <b>&\ndruga linia\n\nakapit"
        result = self.call("add_letter", case_id=self.case.pk, text=text)
        letter = Letter.objects.get(pk=result["letter_id"])
        self.assertEqual(letter.created_by, self.user)
        self.assertEqual((letter.genre, letter.status), ("app_message", "done"))
        self.assertEqual(letter.name, f"Odp: {self.case}")
        self.assertEqual(letter.text, text)
        self.assertIn("&lt;b&gt;", letter.html)
        self.case.refresh_from_db()
        self.assertFalse(self.case.handled)

    def test_case_is_reported_without_the_broker(self):
        with (
            mock.patch(
                "poradnia.cases.tasks.process_new_case_pipeline_task.delay",
                side_effect=OSError,
            ),
            self.assertLogs("django.test", "ERROR"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            result = self.call("create_case", subject="Gmina X", text="Opis")
        self.assertFalse(result["already_reported"])
        self.assertIn([self.user.email], [message.to for message in mail.outbox])

    @override_settings(RICH_TEXT_ENABLED=True)
    def test_case_formatting(self):
        text = "**Ważne**\n\n- raz\n- dwa"
        with mock.patch("poradnia.cases.tasks.process_new_case_pipeline_task.delay"):
            result = self.call("create_case", subject="Gmina X", text=text)
        letter = Letter.objects.get(case_id=result["id"])
        self.assertEqual(letter.text, text)
        shown = str(letter.render_as_html())
        self.assertIn("<strong>Ważne</strong>", shown)
        self.assertIn("<li>raz</li>", shown)

    def test_letter_formatting(self):
        text = (
            "## Wniosek\n\n**Ważne** i [link](https://example.com)\n\n"
            "- raz\n- dwa\n\n[zły](javascript:alert(1))<script>alert(1)</script>"
        )
        result = self.call("add_letter", case_id=self.case.pk, text=text)
        letter = Letter.objects.get(pk=result["letter_id"])
        for part in (
            "<h2>Wniosek</h2>",
            "<strong>Ważne</strong>",
            '<a href="https://example.com">link</a>',
            "<li>raz</li>",
        ):
            self.assertIn(part, letter.html)
        self.assertNotIn("<script", letter.html)
        self.assertNotIn('href="javascript', letter.html)
        self.assertTrue(letter.text.startswith("Wniosek\n\nWażne i link\n\n"))
        read = self.call("get_letter", letter_id=letter.pk)["text"]
        for part in ("## Wniosek", "**Ważne**", "[link](https://example.com)"):
            self.assertIn(part, read)

    def test_add_letter_notifies_the_team(self):
        staff = StaffFactory()
        assign_perm("can_view", staff, self.case)
        self.call("add_letter", case_id=self.case.pk, text="Nowe pismo")
        self.assertIn([staff.email], [message.to for message in mail.outbox])

    def test_repeated_letter_is_sent_once(self):
        first = self.call("add_letter", case_id=self.case.pk, text="To samo\nraz")
        second = self.call("add_letter", case_id=self.case.pk, text="To samo\nraz")
        self.assertEqual(first["letter_id"], second["letter_id"])
        self.assertTrue(second["already_sent"])
        self.assertEqual(self.case.letter_set.count(), 1)

    def test_letter_opens_closed_case(self):
        Case.objects.filter(pk=self.case.pk).update(status=Case.STATUS.closed)
        self.call("add_letter", case_id=self.case.pk, text="Mam pytanie")
        self.case.refresh_from_db()
        self.assertNotEqual(self.case.status, Case.STATUS.closed)

    def test_writing_needs_permission_in_the_case(self):
        remove_perm("can_add_record", self.user, self.case)
        self.assertFalse(self.call("get_case", case_id=self.case.pk)["can_add_letters"])
        foreign = CaseFactory()
        for case in (self.case, foreign):
            self.call_error("add_letter", case_id=case.pk, text="tekst")
            self.call_error("add_court_case", case_id=case.pk, signature="II SAB 1/26")
        self.assertFalse(Letter.objects.exists())
        self.assertFalse(CourtCase.objects.exists())

    def test_blank_text(self):
        self.call_error("add_letter", case_id=self.case.pk, text=" \n ")
        self.call_error("create_case", subject=" ", text="opis")

    def test_add_court_case(self):
        court = CourtFactory()
        self.call(
            "add_court_case",
            case_id=self.case.pk,
            signature="II SAB/Wa 12/26",
            court_id=court.pk,
        )
        court_case = CourtCase.objects.get()
        self.assertEqual(court_case.case, self.case)
        self.assertEqual(court_case.court, court)
        self.assertEqual(court_case.created_by, self.user)
        error = self.call_error(
            "add_court_case", case_id=self.case.pk, signature="x", court_id=99999999
        )
        self.assertIn("'court_id': Select a valid choice.", error)

    def test_court_cases_of_the_user(self):
        CourtCase.objects.create(
            case=self.case, created_by=StaffFactory(), signature="I SA/Wa 1/26"
        )
        for repeated in (False, True):
            result = self.call(
                "add_court_case", case_id=self.case.pk, signature="II SAB/Wa 12/26"
            )
            self.assertEqual(result["already_added"], repeated)
        (court_case,) = self.call("get_case", case_id=self.case.pk)["court_cases"]
        self.assertEqual(court_case["signature"], "II SAB/Wa 12/26")
        self.assertIsNone(court_case["court"])

    def test_dates_of_the_last_letters(self):
        self.call("add_letter", case_id=self.case.pk, text="Pytanie")
        (case,) = self.call("list_cases")["cases"]
        self.assertIsNotNone(case["last_letter_from_client_on"])
        self.assertIsNone(case["last_letter_from_team_on"])
        LetterFactory(case=self.case, created_by=StaffFactory(), status="done")
        (case,) = self.call("list_cases")["cases"]
        self.assertGreaterEqual(
            case["last_letter_from_team_on"], case["last_letter_from_client_on"]
        )

    @override_settings(
        ACCOUNT_RATE_LIMITS={"mcp_request": "99/m/key", "mcp_write": "1/h/key"}
    )
    def test_write_limit(self):
        self.call("add_letter", case_id=self.case.pk, text="pierwszy")
        self.call_error("add_letter", case_id=self.case.pk, text="drugi")
        self.assertEqual(self.case.letter_set.count(), 1)
        self.call("get_case", case_id=self.case.pk)
