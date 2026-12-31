"""
Tests for judgements Celery tasks.
"""

from unittest.mock import MagicMock, call, patch

from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase

from poradnia.judgements.factories import CourtFactory
from poradnia.judgements.models import Court
from poradnia.judgements.settings import JUDGEMENT_BOT_USERNAME
from poradnia.judgements.tasks import (
    _get_courts_to_process,
    monitor_court_parsers,
    run_court_session_parser,
)


class RunCourtSessionParserTaskTestCase(TestCase):
    """Test the run_court_session_parser Celery task."""

    def setUp(self):
        """Set up test data."""
        self.court = CourtFactory(name="TestCourt", parser_key="WSA_Warszawa")
        # Mock the parser_status property to return True
        Court.parser_status = property(lambda self: True)

    @patch("poradnia.judgements.tasks.Manager")
    def test_task_execution_success(self, mock_manager_class):
        """Test successful task execution."""
        # Setup mocks
        mock_manager = MagicMock()
        mock_manager_class.return_value = mock_manager

        # Execute task
        result = run_court_session_parser()

        # Assertions
        self.assertEqual(result["status"], "completed_success")
        self.assertEqual(result["courts_succeeded"], 1)
        self.assertEqual(result["courts_failed"], 0)

        # Verify manager was called
        mock_manager.handle_court.assert_called_once_with(self.court)

    @patch("poradnia.judgements.tasks.Manager")
    def test_task_execution_with_court_filter(self, mock_manager_class):
        """Test task execution with court ID filter."""
        # Create additional courts
        CourtFactory(name="OtherCourt")
        Court.parser_status = property(lambda self: True)

        mock_manager = MagicMock()
        mock_manager_class.return_value = mock_manager

        # Execute task with court filter
        result = run_court_session_parser(court_ids=[self.court.id])

        # Should only process the filtered court
        self.assertEqual(result["courts_succeeded"], 1)
        mock_manager.handle_court.assert_called_once_with(self.court)

    @patch("poradnia.judgements.tasks.Manager")
    def test_task_execution_with_parser_filter(self, mock_manager_class):
        """Test task execution with parser key filter."""
        # Create court with different parser
        CourtFactory(name="OtherCourt", parser_key="WSA_Gliwice")
        Court.parser_status = property(lambda self: True)

        mock_manager = MagicMock()
        mock_manager_class.return_value = mock_manager

        # Execute task with parser filter
        result = run_court_session_parser(parser_key="WSA_Warszawa")

        # Should only process courts with matching parser
        self.assertEqual(result["courts_succeeded"], 1)
        mock_manager.handle_court.assert_called_once_with(self.court)

    def test_task_execution_no_courts(self):
        """Test task execution when no courts match criteria."""
        # Delete the court or make it inactive
        self.court.delete()

        result = run_court_session_parser()

        self.assertEqual(result["status"], "completed_no_courts")
        self.assertEqual(result["courts_succeeded"], 0)

    @patch("poradnia.judgements.tasks.Manager")
    def test_task_execution_partial_failure(self, mock_manager_class):
        """Test task execution with some courts failing."""
        # Create multiple courts
        court2 = CourtFactory(name="Court2", parser_key="WSA_Warszawa")
        Court.parser_status = property(lambda self: True)

        # Setup mock to fail for one court
        mock_manager = MagicMock()
        mock_manager_class.return_value = mock_manager

        def side_effect(court):
            if court == court2:
                raise Exception("Parser error")

        mock_manager.handle_court.side_effect = side_effect

        # Execute task
        result = run_court_session_parser()

        # Should have partial success
        self.assertEqual(result["status"], "completed_partial")
        self.assertEqual(result["courts_succeeded"], 1)
        self.assertEqual(result["courts_failed"], 1)
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(result["errors"][0]["court_id"], court2.id)

    def test_invalid_parser_key(self):
        """Test task execution with invalid parser key."""
        # Should raise ValueError for invalid parser key
        with self.assertRaises(ValueError):
            run_court_session_parser(parser_key="invalid_parser")

    def test_judgement_bot_creation(self):
        """Test that judgement bot user is created if it doesn't exist."""
        # Ensure bot user doesn't exist
        User = get_user_model()
        User.objects.filter(username=JUDGEMENT_BOT_USERNAME).delete()

        with patch("poradnia.judgements.tasks.Manager"):
            run_court_session_parser()

        # Verify bot user was created
        bot_user = User.objects.get(username=JUDGEMENT_BOT_USERNAME)
        self.assertIsNotNone(bot_user)


class RunCourtSessionParserTimeLimitTestCase(TestCase):
    """The clock starts at 100 s and the soft limit is 60 s, so it ends at 160 s.

    A request takes up to 17 s and 5 s is the margin, so a court can start
    until 138 s.
    """

    def setUp(self) -> None:
        parser_status = patch.object(Court, "parser_status", property(lambda _: True))
        parser_status.start()
        self.addCleanup(parser_status.stop)
        self.courts = [
            CourtFactory(name=name, parser_key="WSA_Warszawa")
            for name in ("First", "Second", "Third")
        ]

    def _run(self, times: list[int], handle_court: object = None) -> dict:
        """Run the task. The clock shows `times` before each court."""
        with (
            patch.object(run_court_session_parser, "soft_time_limit", 60),
            patch(
                "poradnia.judgements.tasks._get_courts_to_process",
                return_value=self.courts,
            ),
            patch("poradnia.judgements.tasks.time") as clock,
            patch("poradnia.judgements.tasks.Manager") as manager,
        ):
            clock.monotonic.side_effect = [100, *times]
            self.handle = manager.return_value.handle_court
            self.handle.side_effect = handle_court
            return run_court_session_parser()

    def _assert_skipped(self, result: dict, courts: list[Court]) -> None:
        self.assertEqual(result["courts_skipped"], len(courts))
        self.assertEqual(
            result["skipped_courts"],
            [{"court_id": c.id, "court_name": str(c)} for c in courts],
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(f"{len(courts)} of 3 court(s) skipped", mail.outbox[0].subject)
        for court in self.courts:
            self.assertEqual(f"(id={court.id})" in mail.outbox[0].body, court in courts)

    def test_all_courts_fit(self) -> None:
        result = self._run([101, 120, 138])

        self.assertEqual(self.handle.call_args_list, [call(c) for c in self.courts])
        self.assertEqual(result["status"], "completed_success")
        self.assertEqual(result["courts_succeeded"], 3)
        self.assertEqual(result["courts_skipped"], 0)
        self.assertEqual(result["skipped_courts"], [])
        self.assertEqual(mail.outbox, [])

    def test_no_time_for_the_second_court(self) -> None:
        result = self._run([101, 139])

        self.handle.assert_called_once_with(self.courts[0])
        self.assertEqual(result["status"], "completed_partial")
        self.assertEqual(result["courts_succeeded"], 1)
        self.assertEqual(result["errors"], [])
        self._assert_skipped(result, self.courts[1:])

    def test_first_court_fails_and_no_time_for_the_rest(self) -> None:
        result = self._run([101, 139], handle_court=OSError)

        self.assertEqual(result["status"], "failed_all_courts")
        self.assertEqual(result["courts_failed"], 1)
        self._assert_skipped(result, self.courts[1:])

    def test_no_time_for_any_court(self) -> None:
        result = self._run([139])

        self.handle.assert_not_called()
        self.assertEqual(result["status"], "skipped_all_courts")
        self._assert_skipped(result, self.courts)

    def test_limit_exceeded_during_a_court_keeps_the_summary(self) -> None:
        result = self._run([101, 102], handle_court=[None, SoftTimeLimitExceeded])

        self.assertEqual(self.handle.call_count, 2)
        self.assertEqual(result["status"], "completed_partial")
        self.assertEqual(result["courts_succeeded"], 1)
        self.assertEqual(result["courts_failed"], 0)
        self._assert_skipped(result, self.courts[1:])


class GetCourtsQuerysetTestCase(TestCase):
    """Test the _get_courts_queryset helper function."""

    def setUp(self):
        """Set up test data."""
        self.court1 = CourtFactory(name="Court1", parser_key="WSA_Warszawa")
        self.court2 = CourtFactory(name="Court2", parser_key="WSA_Gliwice")
        # Mock parser_status to return True
        Court.parser_status = property(lambda self: True)

    def test_no_filters(self):
        """Test getting all courts with no filters."""
        courts = list(_get_courts_to_process())
        self.assertEqual(len(courts), 2)
        self.assertIn(self.court1, courts)
        self.assertIn(self.court2, courts)

    def test_order_changes_between_runs(self):
        CourtFactory.create_batch(6, parser_key="WSA_Warszawa")
        orders = {
            tuple(court.pk for court in _get_courts_to_process()) for _ in range(10)
        }
        self.assertGreater(len(orders), 1)

    def test_court_id_filter(self):
        """Test filtering by court IDs."""
        courts = list(_get_courts_to_process(court_ids=[self.court1.id]))
        self.assertEqual(len(courts), 1)
        self.assertEqual(courts[0], self.court1)

    def test_parser_key_filter(self):
        """Test filtering by parser key."""
        courts = list(_get_courts_to_process(parser_key="WSA_Warszawa"))
        self.assertEqual(len(courts), 1)
        self.assertEqual(courts[0], self.court1)

    def test_combined_filters(self):
        """Test combining court ID and parser key filters."""
        courts = list(
            _get_courts_to_process(
                court_ids=[self.court1.id], parser_key="WSA_Warszawa"
            )
        )
        self.assertEqual(len(courts), 1)
        self.assertEqual(courts[0], self.court1)

        # Test with mismatched filters
        courts = list(
            _get_courts_to_process(court_ids=[self.court1.id], parser_key="WSA_Gliwice")
        )
        self.assertEqual(len(courts), 0)

    def test_inactive_parser_exclusion(self):
        """Test that courts with inactive parsers are excluded."""

        # Mock parser_status to return False for court2
        def parser_status_side_effect(court_instance):
            return court_instance.id == self.court1.id

        with patch.object(
            Court,
            "parser_status",
            new_callable=lambda: property(parser_status_side_effect),
        ):
            courts = list(_get_courts_to_process())
            self.assertEqual(len(courts), 1)
            self.assertEqual(courts[0], self.court1)


class MonitorCourtParsersTaskTestCase(TestCase):
    """Tests for the monitor_court_parsers celery task."""

    @patch("poradnia.judgements.tasks.mail_admins")
    @patch("poradnia.judgements.tasks.unittest.TextTestRunner")
    @patch("poradnia.judgements.tasks.unittest.TestLoader")
    def test_sends_no_email_when_all_pass(
        self, mock_loader_class, mock_runner_class, mock_mail_admins
    ):
        mock_result = MagicMock()
        mock_result.wasSuccessful.return_value = True
        mock_result.testsRun = 1
        mock_runner_class.return_value.run.return_value = mock_result
        mock_loader_class.return_value.loadTestsFromTestCase.return_value = MagicMock()

        result = monitor_court_parsers()

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["tests_run"], 1)
        mock_mail_admins.assert_not_called()

    @patch("poradnia.judgements.tasks.mail_admins")
    @patch("poradnia.judgements.tasks.unittest.TextTestRunner")
    @patch("poradnia.judgements.tasks.unittest.TestLoader")
    def test_sends_email_when_parsers_fail(
        self, mock_loader_class, mock_runner_class, mock_mail_admins
    ):
        mock_result = MagicMock()
        mock_result.wasSuccessful.return_value = False
        mock_result.testsRun = 3
        mock_result.failures = [("test1", "traceback1"), ("test2", "traceback2")]
        mock_result.errors = []
        mock_runner_class.return_value.run.return_value = mock_result
        mock_loader_class.return_value.loadTestsFromTestCase.return_value = MagicMock()

        result = monitor_court_parsers()

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failures"], 2)
        self.assertEqual(result["errors"], 0)
        mock_mail_admins.assert_called_once()
        subject = mock_mail_admins.call_args[1]["subject"]
        self.assertIn("2", subject)

    @patch("poradnia.judgements.tasks.mail_admins")
    @patch("poradnia.judgements.tasks.unittest.TextTestRunner")
    @patch("poradnia.judgements.tasks.unittest.TestLoader")
    def test_errors_counted_in_email_subject(
        self, mock_loader_class, mock_runner_class, mock_mail_admins
    ):
        mock_result = MagicMock()
        mock_result.wasSuccessful.return_value = False
        mock_result.testsRun = 2
        mock_result.failures = []
        mock_result.errors = [("test1", "error1")]
        mock_runner_class.return_value.run.return_value = mock_result
        mock_loader_class.return_value.loadTestsFromTestCase.return_value = MagicMock()

        result = monitor_court_parsers()

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failures"], 0)
        self.assertEqual(result["errors"], 1)
        mock_mail_admins.assert_called_once()
        subject = mock_mail_admins.call_args[1]["subject"]
        self.assertIn("1", subject)
