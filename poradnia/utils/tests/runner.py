import multiprocessing
from unittest.mock import patch

from django.db import transaction
from django.test.runner import DiscoverRunner


def _in_transaction():
    # The outermost transaction of a TestCase is the test's own.
    blocks = transaction.get_connection().atomic_blocks
    return bool(blocks) and not blocks[0]._from_testcase


class TestRunner(DiscoverRunner):
    """
    Let TestCase send mail at once, as it never commits its transaction.

    Otherwise mail.outbox would stay empty and a test that no mail is sent would
    pass without checking anything. TransactionTestCase sends after the commit,
    as in production.
    """

    __test__ = False

    def __init__(self, *args, **kwargs):
        # Python 3.14 starts processes with "forkserver" by default. Django 5.2
        # cannot run parallel tests in them: they have no connection to their
        # copy of the database, nor the patch below.
        if "fork" in multiprocessing.get_all_start_methods():
            multiprocessing.set_start_method("fork", force=True)
        super().__init__(*args, **kwargs)

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        self._mail_patch = patch(
            "poradnia.template_mail.utils.in_transaction", _in_transaction
        )
        self._mail_patch.start()

    def teardown_test_environment(self, **kwargs):
        self._mail_patch.stop()
        super().teardown_test_environment(**kwargs)
