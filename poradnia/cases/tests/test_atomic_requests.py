from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase
from django.urls import reverse

from poradnia.cases.factories import CaseFactory
from poradnia.cases.models import Case
from poradnia.users.factories import StaffFactory


class AiRequestTransactionTestCase(TransactionTestCase):
    """n8n may call back before the view ends, so its row must be saved by then."""

    def test_views_calling_n8n_run_without_a_transaction(self):
        user = StaffFactory(is_superuser=True)
        case = CaseFactory()
        self.client.force_login(user)
        for name, method, result in (
            ("search_articles", "search_articles_for_case", True),
            ("classify_and_search_articles", "search_articles_for_case", True),
            ("request_ai_tags", "request_ai_tags_for_case", True),
            ("find_similar_cases", "find_similar_cases", (True, "started")),
        ):
            states = []

            def call(*args, **kwargs):
                states.append(connection.in_atomic_block)
                return result

            with self.subTest(name), patch.object(Case, method, side_effect=call):
                self.client.post(reverse(f"cases:{name}", args=[case.pk]))
                self.assertEqual(states, [False])
