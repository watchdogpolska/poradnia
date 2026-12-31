# import inspect
import datetime
import inspect
import os
import socket

import requests
from django.conf import settings
from django.test import SimpleTestCase, TestCase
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
        # 8:45 in Warsaw. In UTC, so that the test does not repeat the conversion.
        expected_time = datetime.datetime(2021, 11, 30, 7, 45, tzinfo=datetime.UTC)
        parser = CourtFactory(parser_key="WSA_Bialystok").get_parser()
        session_row = next(parser.get_session_rows())
        self.assertEqual(session_row.datetime, expected_time)

    def test_time_of_a_session(self) -> None:
        for day, hour, expected in (
            ("2026-12-09", "09:00", "2026-12-09T08:00:00+00:00"),
            ("2026-07-09", "09:00", "2026-07-09T07:00:00+00:00"),
            # Without an hour the session is at midnight in Warsaw.
            ("2026-12-09", "", "2026-12-08T23:00:00+00:00"),
            ("2026-07-09", "", "2026-07-08T22:00:00+00:00"),
        ):
            with self.subTest(day=day, hour=hour):
                time = parser_registry["NSA"]().get_datetime(
                    {"Data": day, "Godz.": hour}
                )
                self.assertEqual(time.astimezone(datetime.UTC).isoformat(), expected)

    def _get_descriptions(self, *rows: str) -> list[str]:
        header = (
            "Sygnatura",
            "Data",
            "Godz.",
            "Sala",
            "Typ",
            "Symbol",
            "Skład sędziowski",
            "Przedmiot / Wynik",
        )
        table = "<tr>" + "".join(f"<th>{name}</th>" for name in header) + "</tr>"
        table += "".join(f"<tr>{row}</tr>" for row in rows)
        parser = parser_registry["WSA_Wroclaw"]()
        parser.get_content = lambda: f'<table id="tabela">{table}</table>'
        return [row.description for row in parser.get_session_rows()]

    def test_description_with_outcome(self) -> None:
        # Both ways in which the courts write the outcome and the link.
        start = (
            "<td>IV SA/Wr 475/26</td><td>2026-12-09</td><td>09:00</td>"
            "<td>sala B</td><td>jawne</td><td>6480</td>"
            "<td>A. Pierwsza (spr.)<br> B. Drugi<br> C. Trzecia</td>"
        )
        link = '<a href="http://orzeczenia.nsa.gov.pl/doc/1A"><img src="S.jpg"></a>'
        subject = (
            "odmowa udostępnienia\ninformacji<br><br>"
            "<b>*Uchylono decyzję<br>*Zasądzono zwrot kosztów"
        )
        expected = (
            "IV SA/Wr 475/26, 09.12.2026 09:00\n"
            "Przedmiot: odmowa udostępnienia; informacji\n"
            "Wynik: Uchylono decyzję; Zasądzono zwrot kosztów\n"
            "Orzeczenie: http://orzeczenia.nsa.gov.pl/doc/1A\n"
            "Typ: jawne\n"
            "Sala: sala B\n"
            "Skład sędziowski: A. Pierwsza (spr.), B. Drugi, C. Trzecia\n"
            "Symbol: 6480"
        )
        self.assertEqual(
            self._get_descriptions(
                f"{start}<td>{subject}  {link}</b></td>",
                f"{start}<td>{subject.replace('*', '')}</b>  {link}</td>",
            ),
            [expected, expected],
        )

    def test_description_without_hour_and_outcome(self) -> None:
        self.assertEqual(
            self._get_descriptions(
                "<td>IV SAB/Wr 1090/26</td><td>2027-02-23</td><td></td><td>sala D</td>"
                "<td>niejawne</td><td>658/6480</td><td>A. Pierwsza</td>"
                "<td>bezczynność organu</td>"
            ),
            [
                "IV SAB/Wr 1090/26, 23.02.2027 (bez godziny)\n"
                "Przedmiot: bezczynność organu\n"
                "Typ: niejawne\n"
                "Sala: sala D\n"
                "Skład sędziowski: A. Pierwsza\n"
                "Symbol: 658/6480"
            ],
        )

    @my_vcr.use_cassette()
    def test_parse_wroclaw_successfuly(self):
        parser = parser_registry["WSA_Wroclaw"]()
        self.assertTrue(
            any(x.signature == "IV SAB/Wr 350/21" for x in parser.get_session_rows())
        )
