"""What a person does, and what they have to hear.

Every function gets a Reader that is signed in, in the accessibility mode. Compare
only the words that matter: the rest depends on the version of Orca.
"""


def hear(speech, *phrases):
    said = " ".join(speech)
    for phrase in phrases:
        assert phrase in said, f"Not said: {phrase!r}. Said: {said!r}"


async def form_field(reader):
    await reader.open("/wydarzenia/sprawa-2/")
    hear(await reader.focus('[name="event-text"]'), "Przedmiot", "wymagane")


async def search_window(reader):
    await reader.open("/sprawy/")
    link = 'a[data-bs-target="#navsearch_modal"]'
    hear(await reader.focus(link), "Wyszukaj")
    hear(await reader.press("Return"), "Nazwa użytkownika/numer sprawy/nazwa sprawy:")
    # The focus goes back to the link.
    hear(await reader.press("Escape"), "Wyszukaj")


async def table_filter(reader):
    await reader.open("/sprawy/table/")
    hear(await reader.focus("#handled_yes"), "Tak", "zaznaczony")
    hear(await reader.press("space"), "niezaznaczony")


SCENARIOS = [form_field, search_window, table_filter]
