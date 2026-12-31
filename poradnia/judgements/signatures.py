"""Signatures of administrative court cases, such as IV SAB/Wr 708/26.

A court session is found only when the signature is written exactly as on the
court's website and is assigned to the right court.
"""

import re

# The abbreviation after the slash names the voivodeship administrative court.
PARSER_KEYS = {
    "Bk": "WSA_Bialystok",
    "Bd": "WSA_Bydgoszcz",
    "Gd": "WSA_Gdansk",
    "Gl": "WSA_Gliwice",
    "Go": "WSA_Gorzow",
    "Ke": "WSA_Kielce",
    "Kr": "WSA_Krakow",
    "Lu": "WSA_Lublin",
    "Łd": "WSA_Lodz",
    "Ol": "WSA_Olsztyn",
    "Op": "WSA_Opole",
    "Po": "WSA_Poznan",
    "Rz": "WSA_Rzeszow",
    "Sz": "WSA_Szczecin",
    "Wa": "WSA_Warszawa",
    "Wr": "WSA_Wroclaw",
}

WSA = re.compile(
    r"([IVX]+)\s*(SAB|SA|SO|SPP)\s*/\s*([a-zł]{2})\s*(\d+)\s*/\s*(?:20)?(\d{2})",
    re.IGNORECASE,
)
# Case matters here: "Gz" is used by commercial courts.
NSA = re.compile(
    r"([IVX]+)\s*([OFG](?:SK|SAB|Z|W|PP|PS|NP))\s*(\d+)\s*/\s*(?:20)?(\d{2})"
)


def parse_signature(text: str) -> tuple[str, str | None]:
    """Return the signature as courts write it and the parser key of its court.

    The key is None for other courts. Their signatures only lose extra spaces.
    """
    text = " ".join(text.split())
    if match := WSA.fullmatch(text):
        division, register, court, number, year = match.groups()
        court = court.capitalize()
        if court in PARSER_KEYS:
            signature = f"{division.upper()} {register.upper()}/{court} {number}/{year}"
            return signature, PARSER_KEYS[court]
    if match := NSA.fullmatch(text):
        division, register, number, year = match.groups()
        return f"{division} {register} {number}/{year}", "NSA"
    return text, None
