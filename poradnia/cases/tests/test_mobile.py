import yaml
from django.test import TestCase
from django.urls import reverse
from guardian.shortcuts import assign_perm

from poradnia.cases.factories import CaseFactory
from poradnia.cases.models import Case
from poradnia.events.factories import EventFactory
from poradnia.judgements.factories import CourtCaseFactory
from poradnia.letters.factories import AttachmentFactory, LetterFactory
from poradnia.letters.models import Letter
from poradnia.users.factories import UserFactory


class MobileCaseListStatusTests(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.cases = {
            status: CaseFactory(client=self.user, status=status)
            for status in (
                Case.STATUS.free,
                Case.STATUS.assigned,
                Case.STATUS.moderated,
                Case.STATUS.closed,
            )
        }
        self.client.force_login(self.user)

    def get_cases(self, status):
        response = self.client.get(reverse("mobile:cases"), {"status": status})
        self.assertEqual(response.status_code, 200)
        return response, {case.pk for case in response.context["object_list"]}

    def test_unassigned_shows_only_free_cases(self):
        response, shown = self.get_cases("unassigned")
        self.assertEqual(shown, {self.cases[Case.STATUS.free].pk})
        self.assertEqual(response.context["active_case_status"], "unassigned")

    def test_in_progress_shows_assigned_and_moderated_cases(self):
        _, shown = self.get_cases("in_progress")
        self.assertEqual(
            shown,
            {
                self.cases[Case.STATUS.assigned].pk,
                self.cases[Case.STATUS.moderated].pk,
            },
        )

    def test_status_counts_include_new_groups(self):
        response, _ = self.get_cases("open")
        counts = response.context["case_status_counts"]
        self.assertEqual(
            (counts["open"], counts["unassigned"], counts["in_progress"]), (3, 1, 2)
        )
        self.assertEqual(counts["closed"], 1)
        self.assertContains(response, "Nieprzydzielone (1)")
        self.assertContains(response, "W toku (2)")

    def test_unknown_status_falls_back_to_open(self):
        response, shown = self.get_cases("bogus")
        self.assertEqual(response.context["active_case_status"], "open")
        self.assertNotIn(self.cases[Case.STATUS.closed].pk, shown)

    def test_card_marks_cases_with_visible_attachments(self):
        free = self.cases[Case.STATUS.free]
        assigned = self.cases[Case.STATUS.assigned]
        AttachmentFactory(letter__case=free, letter__created_by=self.user)
        AttachmentFactory(letter__case=assigned, letter__status="staff")
        response, _ = self.get_cases("all")
        marked = {
            case.pk for case in response.context["object_list"] if case.has_attachments
        }
        self.assertEqual(marked, {free.pk})
        self.assertContains(response, "Sprawa ma załączniki", count=2)

    def test_case_thread_lists_attachments_by_file_name(self):
        case = self.cases[Case.STATUS.free]
        attachment = AttachmentFactory(letter__case=case, letter__created_by=self.user)
        response = self.client.get(reverse("mobile:case", kwargs={"pk": case.pk}))
        preview = reverse("mobile:attachment_preview", kwargs={"pk": attachment.pk})
        self.assertContains(response, f'href="{preview}"')
        self.assertContains(response, attachment.filename)
        self.assertNotContains(response, "Podgląd:")


class MobileCaseTests(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.case = CaseFactory(client=self.user, name="Sprawa  <b>testowa</b>")
        self.letter = LetterFactory(
            case=self.case, created_by=self.user, text="Treść mojego pisma"
        )
        self.attachment = AttachmentFactory(letter=self.letter)
        LetterFactory(
            case=self.case,
            created_by=UserFactory(is_staff=True),
            status=Letter.STATUS.staff,
            text="Notatka zespołu",
        )
        EventFactory(case=self.case, public=True, text="Termin w sądzie")
        self.signature = CourtCaseFactory(case=self.case, created_by=self.user)
        self.other_signature = CourtCaseFactory(case=self.case)
        self.client.force_login(self.user)

    def get(self, name, **kwargs):
        kwargs = kwargs or {"pk": self.case.pk}
        return self.client.get(reverse(name, kwargs=kwargs))

    def test_case_page_links_reply_export_and_signature(self):
        response = self.get("mobile:case")
        self.assertTemplateUsed(response, "mobile/case.html")
        for name, kwargs in (
            ("mobile:reply", {"case_pk": self.case.pk}),
            ("mobile:add_signature", {"case_pk": self.case.pk}),
            ("mobile:case_export", {"pk": self.case.pk}),
        ):
            self.assertContains(response, f'href="{reverse(name, kwargs=kwargs)}"')
        self.assertContains(response, self.signature.signature)
        self.assertNotContains(response, self.other_signature.signature)
        self.assertNotContains(response, "Notatka zespołu")

    def assert_case_queries(self, name, expected):
        # Warm shared caches before counting full requests.
        self.get(name)
        for letters, attachments in ((1, 1), (6, 3)):
            with self.subTest(letters=letters, attachments=attachments):
                case = CaseFactory(client=self.user)
                CourtCaseFactory(case=case, created_by=self.user)
                messages = LetterFactory.create_batch(
                    letters, case=case, created_by=self.user
                )
                files = [
                    AttachmentFactory(
                        letter=letter, attachment__filename=f"{letter.pk}-{i}.jpg"
                    )
                    for letter in messages
                    for i in range(attachments)
                ]

                with self.assertNumQueries(expected):
                    response = self.get(name, pk=case.pk)
                for letter in messages:
                    self.assertContains(response, letter.text)
                for attachment in files:
                    self.assertContains(response, attachment.filename)

    def test_case_page_query_count(self):
        # Session/user (2), global/object permissions (4), case, records,
        # attachments and signatures (4), template permissions (2), and
        # the transaction of the request (2).
        self.assert_case_queries("mobile:case", 14)

    def test_export_query_count(self):
        # Same twelve shared queries, plus the team and client.
        self.assert_case_queries("mobile:case_export", 14)

    def test_export_downloads_markdown_with_frontmatter(self):
        response = self.get("mobile:case_export")
        self.assertEqual(response["Content-Type"], "text/markdown; charset=utf-8")
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="sprawa-{self.case.pk}.md"',
        )
        self.assertEqual(response["Cache-Control"], "private, no-store")
        body = response.content.decode()
        _, frontmatter, markdown = body.split("---\n", 2)
        data = yaml.safe_load(frontmatter)
        self.assertEqual(data["case_id"], self.case.pk)
        self.assertEqual(data["client"], self.user.get_nicename())
        self.assertNotIn("handled", data)
        self.assertEqual(
            [entry["signature"] for entry in data["court_signatures"]],
            [self.signature.signature],
        )
        messages = [r for r in data["records"] if r["type"] == "message"]
        self.assertEqual([m["text"] for m in messages], ["Treść mojego pisma"])
        self.assertEqual(
            messages[0]["attachments"][0]["name"], self.attachment.filename
        )
        self.assertIn(
            f"# Sprawa #{self.case.pk} — Sprawa &lt;b&gt;testowa&lt;/b&gt;", markdown
        )
        self.assertIn("    Treść mojego pisma", markdown)
        self.assertIn("## Termin", markdown)
        self.assertIn(f"    {self.attachment.filename}", markdown)
        self.assertNotIn("Notatka zespołu", body)

    def test_export_text_preview_is_inline_plain_text(self):
        response = self.get("mobile:case_export_text")
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")
        self.assertTrue(response["Content-Disposition"].startswith("inline;"))

    def test_staff_export_includes_team_fields(self):
        staff = UserFactory(is_staff=True)
        assign_perm("can_view", staff, self.case)
        self.client.force_login(staff)
        data = yaml.safe_load(
            self.get("mobile:case_export").content.decode().split("---\n", 2)[1]
        )
        self.assertIn("handled", data)
        self.assertIn(
            self.other_signature.signature,
            [entry["signature"] for entry in data["court_signatures"]],
        )
        self.assertIn("Notatka zespołu", [r.get("text") for r in data["records"]])

    def test_export_of_foreign_case_is_denied(self):
        self.client.force_login(UserFactory())
        self.assertEqual(self.get("mobile:case_export").status_code, 403)
