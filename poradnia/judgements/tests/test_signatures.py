from django.test import SimpleTestCase

from poradnia.judgements.registry import get_parser_keys
from poradnia.judgements.signatures import PARSER_KEYS, parse_signature


class ParseSignatureTestCase(SimpleTestCase):
    def test_signatures(self) -> None:
        for text, expected in {
            "IV SAB/Wr 708/26": ("IV SAB/Wr 708/26", "WSA_Wroclaw"),
            "IVSAB/Wr708/26": ("IV SAB/Wr 708/26", "WSA_Wroclaw"),
            "ii sa/łd 3 / 2024": ("II SA/Łd 3/24", "WSA_Lodz"),
            "II\u00a0SA/Wa  1417/23": ("II SA/Wa 1417/23", "WSA_Warszawa"),
            "III  OSK 907/2026": ("III OSK 907/26", "NSA"),
            "III OZ 658/26": ("III OZ 658/26", "NSA"),
            # Not an administrative court: only extra spaces are removed.
            "I  ACa 5/24": ("I ACa 5/24", None),
            "VIII Gz 12/24": ("VIII Gz 12/24", None),
            "IV SAB/Xx 708/26": ("IV SAB/Xx 708/26", None),
            "IV SAB/Wr 708/26 i 709/26": ("IV SAB/Wr 708/26 i 709/26", None),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(parse_signature(text), expected)

    def test_every_court_with_a_parser_has_an_abbreviation(self) -> None:
        self.assertEqual({*PARSER_KEYS.values(), "NSA"}, set(get_parser_keys()))
