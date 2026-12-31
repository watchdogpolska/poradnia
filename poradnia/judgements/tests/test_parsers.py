# import inspect
import datetime
import inspect
import os
import socket

import requests
from django.conf import settings
from django.test import SimpleTestCase, TestCase
from pytz import timezone
from vcr import VCR

from poradnia.judgements.factories import CourtFactory
from poradnia.judgements.registry import get_parser_keys

from ..registry import parser_registry


def generator(f, suffix=None):
    filename = f"{f.__self__.__class__.__name__}.{f.__name__}"
    if suffix:
        filename = f"{suffix}.{filename}"
    return os.path.join(os.path.dirname(inspect.getfile(f)), "cassettes", filename)


my_vcr = VCR(
    func_path_generator=generator,
    decode_compressed_response=True,
    serializer="yaml",
    path_transformer=VCR.ensure_suffix(".yaml"),
)


class ParserTimeoutTestCase(SimpleTestCase):
    def test_gives_up_on_server_that_does_not_answer(self):
        with socket.create_server(("127.0.0.1", 0)) as server:
            parser = parser_registry["NSA"]()
            parser.URL = f"http://127.0.0.1:{server.getsockname()[1]}/"
            parser.TIMEOUT = (1, 0.2)
            with (
                self.assertLogs("poradnia.judgements.parsers.nsa", "ERROR"),
                self.assertRaises(requests.exceptions.ReadTimeout),
            ):
                parser.get_content()

    def test_all_courts_fit_in_the_task_time_limit(self) -> None:
        waiting = sum(sum(parser.TIMEOUT) for parser in parser_registry.values())
        self.assertLess(waiting, settings.CELERY_TASK_SOFT_TIME_LIMIT)


class ParserTestCaseMixin(TestCase):
    def test_return_valid_signaturerow(self):
        for parser_key in get_parser_keys():
            court = CourtFactory(parser_key=parser_key)
            with (
                my_vcr.use_cassette(
                    generator(f=self.test_return_valid_signaturerow, suffix=parser_key)
                ),
                self.subTest(parser_key=parser_key),
            ):
                for i, session_row in enumerate(court.get_parser().get_session_rows()):
                    msg = f"Failed for {i} in {parser_key}."
                    self.assertTrue(
                        session_row.signature, msg=msg + "Missing signature"
                    )
                    self.assertTrue(session_row.datetime, msg=msg + "Missing datetime")
                    self.assertTrue(
                        session_row.description, msg=msg + "Missing description"
                    )
                    self.assertIn(
                        member=session_row.signature,
                        container=session_row.description,
                        msg=msg + "Missing signature in description",
                    )

    def test_required_parser(self):
        required_parsers = [
            "NSA",
            "WSA_Bialystok",
            "WSA_Bydgoszcz",
            "WSA_Gdansk",
            "WSA_Gliwice",
            "WSA_Gorzow",
            "WSA_Kielce",
            "WSA_Krakow",
            "WSA_Lodz",
            "WSA_Lublin",
            "WSA_Olsztyn",
            "WSA_Opole",
            "WSA_Poznan",
            "WSA_Rzeszow",
            "WSA_Szczecin",
            "WSA_Warszawa",
            "WSA_Wroclaw",
        ]
        supported = set(get_parser_keys())
        for requirement in required_parsers:
            self.assertIn(requirement, supported, msg=f"Missing {requirement}")

    @my_vcr.use_cassette()
    def test_parse_date_and_hours(self):
        expected_time = datetime.datetime(
            2021, 11, 30, 8, 45, tzinfo=timezone("Europe/Warsaw")
        )
        parser = CourtFactory(parser_key="WSA_Bialystok").get_parser()
        session_row = next(parser.get_session_rows())
        self.assertAlmostEqual(
            expected_time, session_row.datetime, delta=datetime.timedelta(seconds=1)
        )

    @my_vcr.use_cassette()
    def test_parse_wroclaw_successfuly(self):
        parser = parser_registry["WSA_Wroclaw"]()
        self.assertTrue(
            any(x.signature == "IV SAB/Wr 350/21" for x in parser.get_session_rows())
        )
