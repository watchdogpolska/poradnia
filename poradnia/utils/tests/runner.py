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

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        self._mail_patch = patch(
            "poradnia.template_mail.utils.in_transaction", _in_transaction
        )
        self._mail_patch.start()

    def teardown_test_environment(self, **kwargs):
        self._mail_patch.stop()
        super().teardown_test_environment(**kwargs)
