MCP
===

Moduł pozwala klientowi połączyć z Poradnią asystenta, np. Claude, i korzystać przez niego z własnych spraw. Aplikacja działa jako serwer `Model Context Protocol <https://modelcontextprotocol.io/specification/2026-07-28>`_ pod adresem ``/mcp`` i jako serwer autoryzacji OAuth 2.1 (``allauth.idp.oidc``).

Moduł jest domyślnie wyłączony. Bez ``MCP_ENABLED`` żaden z jego adresów nie istnieje.

Narzędzia
---------

Zakres ``cases:read``:

* ``list_cases`` - lista spraw,
* ``get_case`` - listy i wydarzenia w sprawie,
* ``get_letter`` - pełna treść listu,
* ``get_attachment_text`` - tekst odczytany z załącznika,
* ``list_events`` - terminy i rozprawy,
* ``list_courts`` - sądy do użycia w ``add_court_case``.

Zakres ``cases:write``:

* ``create_case`` - zgłoszenie sprawy,
* ``add_letter`` - list w sprawie,
* ``add_court_case`` - sygnatura sprawy sądowej.

Narzędzia korzystają z tych samych zapytań, uprawnień i formularzy co strona. Klient nie zobaczy więc szkiców zespołu ani niepublicznych wydarzeń. Ten sam list lub zgłoszenie wysłane ponownie w ciągu 10 minut nie tworzy duplikatu.

Przez asystenta nie da się dodać plików, zmienić danych konta, hasła, 2FA ani uprawnień w sprawie.

Zasady dostępu
--------------

* Konta zespołu (``is_staff``, ``is_superuser``, ``cases.can_view_all``) nie mogą łączyć aplikacji.
* Token musi być wydany dla adresu ``/mcp``. Sesja z przeglądarki nie wystarcza.
* Token dostępu działa godzinę, token odświeżania 30 dni od ostatniego użycia. Zmiana hasła, zablokowanie konta i odłączenie aplikacji kończą dostęp od razu.
* Użytkownik widzi i odłącza aplikacje na stronie „Połączone aplikacje” w profilu.
* Limity ``mcp_request`` i ``mcp_write`` są w ``ACCOUNT_RATE_LIMITS``.
* Log ``poradnia.mcp`` zawiera narzędzie, numer użytkownika, aplikację i numer sprawy, bez treści.

Włączenie
---------

#. Ustaw ``MCP_ENABLED=True``. ``MCP_CLIENT_HOSTS`` (domyślnie ``claude.ai``) to lista hostów, których aplikacje mogą prosić o dostęp.
#. Uruchom migracje. Tworzą tabele ``allauth.idp.oidc`` i nocne zadanie usuwające wygasłe tokeny.
#. Serwer proxy musi przekazywać do aplikacji ``/mcp``, ``/identity/`` i ``/.well-known/`` oraz nagłówek ``Authorization``.
#. Aplikacja musi mieć dostęp do ``https://claude.ai``, skąd pobiera opis łączonej aplikacji.

Klucz RSA nie jest potrzebny, bo serwer nie wydaje tokenów OpenID.

Kod aplikacji
-------------

Narzędzia
#########
.. automodule:: poradnia.mcp.tools
    :members:

Protokół
########
.. automodule:: poradnia.mcp.protocol
    :members:

Widoki
######
.. automodule:: poradnia.mcp.views
    :members:
