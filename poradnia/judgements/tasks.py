"""
Celery tasks for judgements app.

This module contains Celery tasks for background processing of court-related data,
migrated from management commands to provide better error handling, retry logic,
and monitoring capabilities.
"""

import io
import time
import unittest
from collections.abc import Sequence
from typing import Any

from celery import Task, shared_task
from celery.exceptions import SoftTimeLimitExceeded
from celery.utils.log import get_task_logger
from django.contrib.auth import get_user_model
from django.contrib.auth.base_user import AbstractBaseUser
from django.core.mail import mail_admins

from poradnia.judgements.models import Court, CourtSession
from poradnia.judgements.registry import get_parser_keys, parser_registry
from poradnia.judgements.settings import (
    JUDGEMENT_BOT_EMAIL,
    JUDGEMENT_BOT_USERNAME,
)
from poradnia.judgements.utils import Manager

logger = get_task_logger(__name__)

# Left for saving the last court and the summary.
TIME_MARGIN_SECONDS = 5


@shared_task(
    bind=True,
    ignore_result=False,
)
def run_court_session_parser(
    self: Task,
    court_ids: Sequence[int] | None = None,
    parser_key: str | None = None,
) -> dict[str, Any]:
    """
    Parse court session data from various Polish courts.

    This task processes court session data, creating court sessions and updating
    related records based on data scraped from Polish court websites.

    Args:
        court_ids: Optional sequence of Court IDs to process. If None, process all.
        parser_key: Optional parser key to filter courts. Must exist in registry.

    Returns:
        A dict containing execution summary and any per-court errors.
    """
    # The same choice as in a Celery worker: the limit from the decorator of this
    # task, or else the global one.
    soft_time_limit = self.soft_time_limit or self.app.conf.task_soft_time_limit
    deadline = time.monotonic() + soft_time_limit
    task_id = self.request.id
    normalized_court_ids = _normalize_court_ids(court_ids)

    logger.info(
        "Starting court session parser task id=%s parser_key=%s court_ids=%s",
        task_id,
        parser_key,
        normalized_court_ids,
    )

    result = _initialize_task_result(
        task_id=task_id,
        parser_key=parser_key,
        requested_court_ids=normalized_court_ids,
    )

    judgement_bot = _prepare_task_environment(parser_key)

    courts_list = _get_courts_to_process(
        court_ids=normalized_court_ids,
        parser_key=parser_key,
    )
    result["courts_total"] = len(courts_list)

    if not courts_list:
        return _complete_task_no_courts(result)

    logger.info(
        "Court session parser task id=%s will process %s court(s)",
        task_id,
        len(courts_list),
    )

    _process_all_courts(
        courts_list=courts_list,
        judgement_bot=judgement_bot,
        result=result,
        deadline=deadline,
    )

    result = _finalize_task_result(result)
    if result["courts_skipped"]:
        _mail_skipped_courts(result)
    return result


def _normalize_court_ids(
    court_ids: Sequence[int] | None,
) -> list[int] | None:
    """Normalize incoming court IDs to a plain list of ints or None."""
    if court_ids is None:
        return None
    return [int(court_id) for court_id in court_ids]


def _initialize_task_result(
    *,
    task_id: str,
    parser_key: str | None,
    requested_court_ids: list[int] | None,
) -> dict[str, Any]:
    """Initialize the task result payload."""
    return {
        "status": "started",
        "task_id": task_id,
        "parser_key": parser_key,
        "requested_court_ids": requested_court_ids,
        "courts_total": 0,
        "courts_succeeded": 0,
        "courts_failed": 0,
        "courts_skipped": 0,
        "skipped_courts": [],
        "total_sessions_created": 0,
        "errors": [],
    }


def _prepare_task_environment(parser_key: str | None):
    """Validate inputs and prepare shared task resources."""
    if parser_key and parser_key not in get_parser_keys():
        raise ValueError(f"Invalid parser key: {parser_key}")

    User = get_user_model()
    judgement_bot, created = User.objects.get_or_create(
        username=JUDGEMENT_BOT_USERNAME,
        defaults={"email": JUDGEMENT_BOT_EMAIL},
    )

    if created:
        logger.info(
            "Created judgement bot user username=%s",
            JUDGEMENT_BOT_USERNAME,
        )

    return judgement_bot


def _get_courts_to_process(
    court_ids: Sequence[int] | None = None,
    parser_key: str | None = None,
) -> list[Court]:
    """
    Return the concrete list of courts to process.

    Courts are filtered by optional IDs and parser key, then restricted to those
    with an active parser according to `court.parser_status`. The order is random,
    so that a slow website does not make us skip the same courts every day.
    """
    qs = Court.objects.order_by("?")

    if court_ids:
        qs = qs.filter(id__in=court_ids)

    if parser_key:
        qs = qs.filter(parser_key=parser_key)

    return [court for court in qs if court.parser_status]


def _complete_task_no_courts(result: dict[str, Any]) -> dict[str, Any]:
    """Return a completed result when no courts match the selection criteria."""
    logger.warning(
        "No courts found matching parser_key=%s court_ids=%s",
        result["parser_key"],
        result["requested_court_ids"],
    )
    result.update(
        {
            "status": "completed_no_courts",
            "message": "No courts found matching the specified criteria",
        }
    )
    return result


def _process_all_courts(
    *,
    courts_list: Sequence[Court],
    judgement_bot: AbstractBaseUser,
    result: dict[str, Any],
    deadline: float,
) -> None:
    """Process the courts that fit in the time limit and record the skipped ones."""
    # Manager also logs each action via `logger` directly; these buffers just
    # satisfy its stdout/stderr file-like interface without duplicating that
    # logging (unlike a logger-backed writer would).
    manager = Manager(
        bot=judgement_bot,
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )

    request_budget = max(sum(parser.TIMEOUT) for parser in parser_registry.values())
    try:
        for court in courts_list:
            if deadline - time.monotonic() < request_budget + TIME_MARGIN_SECONDS:
                break
            _process_single_court(court=court, manager=manager, result=result)
    except SoftTimeLimitExceeded:
        # A slow but steady download can take longer than its timeouts. Keep the
        # summary: the interrupted court counts as skipped, like the rest.
        logger.warning(
            "Court session parser task id=%s exceeded its soft time limit",
            result["task_id"],
        )

    processed = result["courts_succeeded"] + result["courts_failed"]
    skipped = courts_list[processed:]
    if skipped:
        result["courts_skipped"] = len(skipped)
        result["skipped_courts"] = [
            {"court_id": court.id, "court_name": str(court)} for court in skipped
        ]
        logger.warning(
            "Court session parser task id=%s ran out of time, skipped %s",
            result["task_id"],
            result["skipped_courts"],
        )


def _mail_skipped_courts(result: dict[str, Any]) -> None:
    """Tell the administrators which courts were not updated in this run."""
    names = "\n".join(
        f"- {court['court_name']} (id={court['court_id']})"
        for court in result["skipped_courts"]
    )
    mail_admins(
        subject=(
            f"Court session parser: {result['courts_skipped']} of "
            f"{result['courts_total']} court(s) skipped"
        ),
        message=(
            f"The task ran out of time (status: {result['status']}).\n"
            f"These courts were not updated in this run:\n\n{names}\n"
        ),
    )


def _process_single_court(
    *,
    court: Court,
    manager: Manager,
    result: dict[str, Any],
) -> None:
    """Process one court, updating success/failure counters and error details."""
    try:
        logger.info("Processing court id=%s name=%s", court.id, str(court))

        sessions_before = _count_court_sessions(court)
        manager.handle_court(court)
        sessions_after = _count_court_sessions(court)

        sessions_created = max(0, sessions_after - sessions_before)

        result["courts_succeeded"] += 1
        result["total_sessions_created"] += sessions_created

        logger.info(
            "Processed court id=%s name=%s sessions_created=%s",
            court.id,
            str(court),
            sessions_created,
        )

    except SoftTimeLimitExceeded:
        raise
    except Exception as exc:
        result["courts_failed"] += 1

        error_msg = f"Failed to process court id={court.id} name={court}: {exc}"
        logger.exception(error_msg)

        result["errors"].append(
            {
                "court_id": court.id,
                "court_name": str(court),
                "error": str(exc),
            }
        )


def _count_court_sessions(court: Court) -> int:
    """Count court sessions linked to the given court."""
    return CourtSession.objects.filter(courtcase__court=court).count()


@shared_task(
    bind=True,
    ignore_result=False,
    time_limit=900,
    soft_time_limit=840,
)
def monitor_court_parsers(self) -> dict[str, Any]:
    """
    Run LiveParserTestCase in-process and email ADMINS if any parsers fail.

    Intended to run weekly (Sunday 06:00 Europe/Warsaw) to detect changes
    in court website structure before the daily session parser breaks silently.
    """
    from poradnia.judgements.tests.test_live_parsers import LiveParserTestCase

    task_id = self.request.id
    logger.info("Starting court parser monitoring task_id=%s", task_id)

    buffer = io.StringIO()
    suite = unittest.TestLoader().loadTestsFromTestCase(LiveParserTestCase)
    runner = unittest.TextTestRunner(stream=buffer, verbosity=2)
    result = runner.run(suite)
    output = buffer.getvalue()

    failures_count = len(result.failures) + len(result.errors)

    if not result.wasSuccessful():
        mail_admins(
            subject=f"Court parser monitoring: {failures_count} parser(s) failed",
            message=output,
        )
        logger.error(
            "Court parser monitoring task_id=%s: %s failure(s)/error(s)",
            task_id,
            failures_count,
        )
        return {
            "status": "failed",
            "task_id": task_id,
            "tests_run": result.testsRun,
            "failures": len(result.failures),
            "errors": len(result.errors),
            "output": output,
        }

    logger.info(
        "Court parser monitoring task_id=%s: all %s test(s) passed",
        task_id,
        result.testsRun,
    )
    return {
        "status": "ok",
        "task_id": task_id,
        "tests_run": result.testsRun,
    }


def _finalize_task_result(result: dict[str, Any]) -> dict[str, Any]:
    """Finalize the task result status and log the final summary."""
    if not result["courts_failed"] and not result["courts_skipped"]:
        result["status"] = "completed_success"
        logger.info(
            "Court session parser completed successfully "
            "task_id=%s courts_total=%s courts_succeeded=%s "
            "sessions_created=%s",
            result["task_id"],
            result["courts_total"],
            result["courts_succeeded"],
            result["total_sessions_created"],
        )
    elif result["courts_succeeded"]:
        result["status"] = "completed_partial"
        logger.warning(
            "Court session parser completed partially "
            "task_id=%s courts_total=%s courts_succeeded=%s courts_failed=%s "
            "courts_skipped=%s",
            result["task_id"],
            result["courts_total"],
            result["courts_succeeded"],
            result["courts_failed"],
            result["courts_skipped"],
        )
    elif not result["courts_failed"]:
        result["status"] = "skipped_all_courts"
        logger.error(
            "Court session parser had no time for any court "
            "task_id=%s courts_total=%s",
            result["task_id"],
            result["courts_total"],
        )
    else:
        result["status"] = "failed_all_courts"
        logger.error(
            "Court session parser failed for all courts "
            "task_id=%s courts_total=%s courts_failed=%s",
            result["task_id"],
            result["courts_total"],
            result["courts_failed"],
        )

    return result
