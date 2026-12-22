import base64
import shutil
import tempfile
from datetime import timedelta
from unittest import mock
from urllib.parse import urlsplit

from django.core.files.base import ContentFile
from django.test import override_settings
from django.utils import timezone

from poradnia.cases.factories import CaseFactory
from poradnia.letters.factories import AttachmentFactory, LetterFactory
from poradnia.letters.models import Attachment, Letter
from poradnia.mcp import files, protocol, tasks
from poradnia.mcp.models import PendingUpload
from poradnia.mcp.tests.base import McpTestCase
from poradnia.users.factories import UserFactory


def inline(name="pismo.pdf", content=b"%PDF-1"):
    return {
        "filename": name,
        "content_base64": base64.b64encode(content).decode(),
    }


class FilesTestCase(McpTestCase):
    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.case = CaseFactory(client=self.user)

    def upload(self, content=b"scan", filename="skan.pdf"):
        link = self.call("create_upload_link", filename=filename)
        return link, self.put(link, content)

    def put(self, link, content):
        # The link has to work for a program that knows nothing else.
        return self.client_class().put(
            urlsplit(link["url"]).path,
            content,
            content_type="application/x-www-form-urlencoded",
        )

    def read(self, letter):
        return [a.attachment.read() for a in letter.attachment_set.order_by("pk")]


class InlineTestCase(FilesTestCase):
    def test_larger_than_the_django_limit(self):
        content = b"x" * (6 * 1024 * 1024)
        result = self.call(
            "add_letter",
            case_id=self.case.pk,
            text="Plik",
            attachments=[inline(content=content), inline("b.txt", b"b")],
        )
        letter = Letter.objects.get(pk=result["letter_id"])
        self.assertEqual(self.read(letter), [content, b"b"])
        self.assertEqual(letter.attachment_set.first().filename, "pismo.pdf")

    def test_new_case_and_data_uri(self):
        item = inline(content=b"foto")
        item["content_base64"] = "data:image/jpeg;base64," + item["content_base64"]
        with mock.patch("poradnia.cases.tasks.process_new_case_pipeline_task.delay"):
            result = self.call(
                "create_case", subject="Gmina", text="Opis", attachments=[item]
            )
        self.assertEqual(self.read(Letter.objects.get(case_id=result["id"])), [b"foto"])

    def test_wrong_files_send_nothing(self):
        for attachments in (
            [{"filename": "a.pdf", "content_base64": "???"}],
            [{"filename": "..", "content_base64": "YQ=="}],
            [{"filename": "a\nb.pdf", "content_base64": "YQ=="}],
            [{"filename": "a.pdf", "content_base64": ""}],
            [{"filename": "a.pdf", "content_base64": "data:text/plain;base64,"}],
            [{"filename": "a.pdf"}],
            ["a.pdf"],
            [inline()] * 11,
        ):
            with self.subTest(attachments[0]):
                self.call_error(
                    "add_letter",
                    case_id=self.case.pk,
                    text="Plik",
                    attachments=attachments,
                )
        self.assertFalse(Letter.objects.exists())

    def test_total_limit(self):
        with mock.patch.object(files, "MAX_INLINE_TOTAL", 5):
            error = self.call_error(
                "add_letter",
                case_id=self.case.pk,
                text="Plik",
                attachments=[inline("a", b"123"), inline("b", b"456")],
            )
        self.assertIn("create_upload_link", error)

    def test_request_limit(self):
        with mock.patch.object(protocol, "MAX_BODY_SIZE", 10):
            self.assertEqual(self.rpc("tools/list").status_code, 413)

    def test_directory_in_the_name_is_dropped(self):
        for name in ("../../etc/passwd", "C:\\tajne\\passwd"):
            self.assertEqual(files.clean_filename(name), "passwd")

    def test_same_text_with_another_file_is_a_new_letter(self):
        def send(*attachments):
            return self.call(
                "add_letter",
                case_id=self.case.pk,
                text="Plik",
                attachments=list(attachments),
            )

        self.assertFalse(send()["already_sent"])
        self.assertFalse(send(inline())["already_sent"])
        self.assertTrue(send(inline())["already_sent"])
        self.assertEqual(self.case.letter_set.count(), 2)


class UploadTestCase(FilesTestCase):
    def test_upload_and_send(self):
        content = b"y" * (4 * 1024 * 1024)
        link, response = self.upload(content, filename="Skarga ąę.pdf")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["size"], len(content))
        self.assertFalse(Attachment.objects.exists())

        arguments = {
            "case_id": self.case.pk,
            "text": "Skarga",
            "upload_ids": [link["upload_id"]],
        }
        result = self.call("add_letter", **arguments)
        letter = Letter.objects.get(pk=result["letter_id"])
        self.assertEqual(self.read(letter), [content])
        self.assertFalse(PendingUpload.objects.get().file)

        repeated = self.call("add_letter", **arguments)
        self.assertEqual(repeated["letter_id"], letter.pk)
        self.assertTrue(repeated["already_sent"])
        self.assertEqual(self.case.letter_set.count(), 1)

    def test_used_file_with_another_text(self):
        link, _response = self.upload()
        ids = [link["upload_id"]]
        self.call("add_letter", case_id=self.case.pk, text="Raz", upload_ids=ids)
        fresh = self.upload()[0]["upload_id"]
        for upload_ids in (ids, [*ids, fresh]):
            error = self.call_error(
                "add_letter", case_id=self.case.pk, text="Dwa", upload_ids=upload_ids
            )
            self.assertIn("Nothing was sent", error)
        self.call_error("create_case", subject="Gmina", text="Raz", upload_ids=ids)
        self.assertEqual(Letter.objects.count(), 1)

    def test_final_name_is_returned(self):
        link, _response = self.upload(filename="za\u0142\u0105cznik 1 \U0001f600.txt")
        result = self.call(
            "add_letter", case_id=self.case.pk, text="x", upload_ids=[link["upload_id"]]
        )
        attachment = Attachment.objects.get(letter=result["letter_id"])
        self.assertEqual(attachment.filename, link["filename"])

    def test_path_is_not_kept(self):
        for name in ("../../etc/passwd", "C:\\tajne\\passwd"):
            link = self.call("create_upload_link", filename=name)
            self.assertEqual(link["filename"], "passwd")
        self.call_error("create_upload_link", filename="a/..")
        self.call_error("create_upload_link", filename="tajne/")

    def test_link_works_once(self):
        link, _response = self.upload()
        self.assertEqual(self.put(link, b"other").status_code, 409)

    def test_wrong_links(self):
        link = self.call("create_upload_link", filename="a.pdf")
        forged = {"url": link["url"] + "x"}
        self.assertEqual(self.put(forged, b"a").status_code, 404)
        with mock.patch.object(files, "LINK_MAX_AGE", -1):
            self.assertEqual(self.put(link, b"a").status_code, 404)
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.put(link, b"a").status_code, 404)

    def test_empty_and_too_large(self):
        link = self.call("create_upload_link", filename="a.pdf")
        response = self.put(link, b"")
        self.assertContains(response, "The file is empty.", status_code=400)
        with mock.patch.object(files, "MAX_UPLOAD_SIZE", 3):
            response = self.put(link, b"1234")
        self.assertContains(response, "larger than 50 MB", status_code=413)
        self.assertEqual(self.put(link, b"1234").status_code, 200)

    def test_unusable_uploads(self):
        empty = self.call("create_upload_link", filename="a.pdf")["upload_id"]
        foreign = PendingUpload.objects.create(
            user=UserFactory(), filename="b", file=ContentFile(b"b", name="b")
        )
        old = self.upload()[0]["upload_id"]
        PendingUpload.objects.filter(pk=old).update(
            created_on=timezone.now() - timedelta(hours=3)
        )
        for pk in (empty, foreign.pk, old):
            self.call_error(
                "add_letter", case_id=self.case.pk, text="Plik", upload_ids=[pk]
            )
        self.assertFalse(Letter.objects.exists())

    def test_old_uploads_are_deleted(self):
        old = self.upload()[0]["upload_id"]
        fresh = self.upload()[0]["upload_id"]
        PendingUpload.objects.filter(pk=old).update(
            created_on=timezone.now() - timedelta(hours=3)
        )
        self.assertEqual(str(PendingUpload.objects.get(pk=old)), "skan.pdf")
        tasks.delete_old_uploads_task()
        self.assertEqual([u.pk for u in PendingUpload.objects.all()], [fresh])


class DownloadTestCase(FilesTestCase):
    def setUp(self):
        super().setUp()
        self.attachment = AttachmentFactory(
            letter=LetterFactory(case=self.case),
            attachment=ContentFile(b"oryginal", name="skan.pdf"),
        )

    def test_size(self):
        def size():
            result = self.call("get_letter", letter_id=self.attachment.letter_id)
            return result["attachments"][0]["size"]

        self.assertEqual(size(), len(b"oryginal"))
        self.attachment.attachment.storage.delete(self.attachment.attachment.name)
        self.assertIsNone(size())

    def get(self, url):
        return self.client_class().get(urlsplit(url).path)

    def get_url(self):
        return self.call("get_attachment_link", attachment_id=self.attachment.pk)["url"]

    def test_download(self):
        response = self.get(self.get_url())
        self.assertEqual(b"".join(response.streaming_content), b"oryginal")
        self.assertIn("skan.pdf", response["Content-Disposition"])

    def test_link_stops_working(self):
        url = self.get_url()
        self.assertEqual(self.get(url + "x").status_code, 404)
        with mock.patch.object(files, "LINK_MAX_AGE", -1):
            self.assertEqual(self.get(url).status_code, 404)
        Letter.objects.update(status="staff")
        self.assertEqual(self.get(url).status_code, 404)

    def test_foreign_and_team_only_attachments(self):
        foreign = AttachmentFactory()
        self.call_error("get_attachment_link", attachment_id=foreign.pk)
        Letter.objects.update(status="staff")
        self.call_error("get_attachment_link", attachment_id=self.attachment.pk)
