import logging

import requests
from lxml import html

from ..models import SessionRow
from ..registry import register_parser
from .base import BaseParser, clean_text

logger = logging.getLogger(__name__)


def get_lines(element: html.HtmlElement) -> list[str]:
    """Return the text of an element split at line breaks, without empty lines."""
    for br in element.iter("br"):
        br.tail = "\n" + (br.tail or "")
    # Some courts start every line of the outcome with an asterisk.
    lines = [
        clean_text(line).strip(" *") for line in element.text_content().split("\n")
    ]
    return [line for line in lines if line]


class NSAETRParser(BaseParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/"
    HOUR_FIELD = "Godz."
    SUBJECT_FIELD = "Przedmiot / Wynik"
    DETAILS = (
        "Przedmiot",
        "Wynik",
        "Orzeczenie",
        "Typ",
        "Sala",
        "Skład sędziowski",
        "Symbol",
        "Sygnatura WSA",
    )
    # Seconds to connect and to wait for data. Every court is on the same server,
    # so a dead one must not use up the time limit of the task for all of them.
    TIMEOUT = (5, 12)
    POST_DATA = {
        "data": "",
        "do": "",
        "kierunek": "rosnaco",
        "porzadek": "termin",
        "przedmiot": "",
        "sala": "",
        "sedzia": "",
        "sygnatura": "",
        "symbol": "",
        "wydzial": "",
        "typ": "",
    }
    HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:145.0) Gecko/20100101 "
            " Firefox/145.0 Chrome/143.0.0.0 Safari/537.36"
        )
    }

    def get_content(self):
        try:
            response = requests.post(
                self.URL,
                data=self.POST_DATA,
                headers=self.HEADERS,
                verify=True,
                timeout=self.TIMEOUT,
            )
        except (
            requests.exceptions.SSLError,
            requests.exceptions.RequestException,
        ) as e:
            logger.error(
                f"Error fetching data from {self.URL}: {e}"
                + f"\nrespone code: {e.response.status_code if e.response else ''}"
                + f"\nrequest data: {self.POST_DATA}"
                + f"\nrequest headers: {self.HEADERS}"
            )
            raise

        logger.info(
            f"Received data from {self.URL}:"
            + f"\nrespone code: {response.status_code}"
            + f"\nrequest data: {self.POST_DATA}"
            + f"\nrequest headers: {self.HEADERS}"
        )

        response.raise_for_status()
        return response.text

    def get_session_rows(self):
        content = self.get_content()
        tree = html.document_fromstring(content)
        table = tree.cssselect("#tabela")[0]
        header = [th.text_content() for th in table.cssselect("th")]
        for table_row in table[1:]:
            cells = dict(zip(header, table_row.cssselect("td")))
            content = self.split_subject(cells.pop(self.SUBJECT_FIELD))
            content |= {name: ", ".join(get_lines(td)) for name, td in cells.items()}
            yield SessionRow(
                signature=content["Sygnatura"],
                datetime=self.get_datetime(content),
                description=self.get_description(content),
            )

    def split_subject(self, cell: html.HtmlElement) -> dict[str, str]:
        """Split the last column: the outcome is in bold and links to the ruling."""
        content = {}
        for link in cell.findall(".//a"):
            content["Orzeczenie"] = link.get("href", "")
            link.drop_tree()
        outcome = cell.find("b")
        if outcome is not None:
            content["Wynik"] = "; ".join(get_lines(outcome))
            outcome.drop_tree()
        content["Przedmiot"] = "; ".join(get_lines(cell))
        return content

    def get_description(self, row: dict[str, str]) -> str:
        """Describe the session. E-mails show only this text, so it has the time."""
        day = self.get_date(row).strftime("%d.%m.%Y")
        hour = row[self.HOUR_FIELD] or "(bez godziny)"
        lines = [f"{row['Sygnatura']}, {day} {hour}"]
        lines += [f"{name}: {row[name]}" for name in self.DETAILS if row.get(name)]
        return "\n".join(lines)


register_parser("NSA")(NSAETRParser)


@register_parser("WSA_Bialystok")
class WSABialystokParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/bialystok/"


@register_parser("WSA_Bydgoszcz")
class WSABydgoszczParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/bydgoszcz/"


@register_parser("WSA_Gdansk")
class WSAGdanskParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/gdansk/"


@register_parser("WSA_Gorzow")
class WSAGorzowParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/gorzow/"


@register_parser("WSA_Kielce")
class WSAKielceParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/kielce/"


@register_parser("WSA_Krakow")
class WSAKrakowParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/krakow/"


@register_parser("WSA_Lublin")
class WSALublinParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/lublin/"


@register_parser("WSA_Lodz")
class WSALodzParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/lodz/"


@register_parser("WSA_Olsztyn")
class WSAOlsztynParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/olsztyn/"


@register_parser("WSA_Opole")
class WSAOpoleParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/opole/"


@register_parser("WSA_Poznan")
class WSAPoznanParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/poznan/"


@register_parser("WSA_Rzeszow")
class WSARzeszowParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/rzeszow/"


@register_parser("WSA_Szczecin")
class WSASzczecinParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/szczecin/"


@register_parser("WSA_Wroclaw")
class WSAWroclawParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/wroclaw/"


@register_parser("WSA_Gliwice")
class GliwiceEParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/gliwice/"


@register_parser("WSA_Warszawa")
class WarsawParser(NSAETRParser):
    URL = "https://ewokanda.nsa.gov.pl/ewokanda/wsa/warszawa/"
