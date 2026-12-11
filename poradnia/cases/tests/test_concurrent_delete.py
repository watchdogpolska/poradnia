import threading
import time
from pathlib import Path

from django.db import connections
from django.db.models.signals import post_delete
from django.test import TransactionTestCase

from poradnia.cases.models import Case, DeleteCaseProxy
from poradnia.letters.factories import AttachmentFactory
from poradnia.letters.models import Attachment, Letter

# How long request A holds its row locks before committing. Request B has to
# read the case's rows in that window, while A has deleted but not committed.
HOLD_SECONDS = 3


class ConcurrentCaseDeleteTestCase(TransactionTestCase):
    """Two overlapping "delete selected" requests for the same case in the
    DeleteCaseProxy admin (e.g. a double submit).

    The pre_delete file cleanup used to save each Attachment/Letter row after
    removing its file. Request B read the rows before request A committed,
    then its save waited on A's row locks; once A committed, the UPDATE matched
    no row, Django fell back to an INSERT and it failed on the letter FK
    (IntegrityError 1452). The cleanup must not write to the rows at all.

    Needs real transactions and separate connections (one per thread), so it
    is a TransactionTestCase.
    """

    def test_overlapping_deletes_of_the_same_case(self):
        attachment = AttachmentFactory()
        case_pk = attachment.letter.case_id
        paths = [Path(attachment.attachment.path), Path(attachment.letter.eml.path)]

        a_deleted_rows = threading.Event()
        errors = {}

        def hold_commit_in_a(sender, instance, **kwargs):
            # Request A: rows deleted, locks held, not committed yet.
            if threading.current_thread().name == "A" and sender is Attachment:
                a_deleted_rows.set()
                time.sleep(HOLD_SECONDS)

        def delete_case(name):
            try:
                DeleteCaseProxy.objects.filter(pk=case_pk).delete()
            except Exception as e:
                errors[name] = repr(e)
            finally:
                connections.close_all()

        post_delete.connect(hold_commit_in_a, dispatch_uid="test_hold_commit_in_a")
        try:
            a = threading.Thread(target=delete_case, args=("A",), name="A")
            a.start()
            self.assertTrue(a_deleted_rows.wait(10), "request A never deleted rows")
            b = threading.Thread(target=delete_case, args=("B",), name="B")
            b.start()
            a.join(30)
            b.join(30)
        finally:
            post_delete.disconnect(dispatch_uid="test_hold_commit_in_a")

        self.assertFalse(a.is_alive() or b.is_alive(), "a delete request hung")
        self.assertEqual(errors, {})
        self.assertFalse(Case.objects.filter(pk=case_pk).exists())
        self.assertFalse(Letter.objects.filter(case_id=case_pk).exists())
        self.assertEqual([p for p in paths if p.exists()], [])
