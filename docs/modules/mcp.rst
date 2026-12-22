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
* ``get_attachment_link`` - link do pobrania oryginału,
* ``list_events`` - terminy i rozprawy,
* ``list_courts`` - sądy do użycia w ``add_court_case``.

Zakres ``cases:write``:

* ``create_case`` - zgłoszenie sprawy,
* ``add_letter`` - list w sprawie,
* ``add_court_case`` - sygnatura sprawy sądowej,
* ``create_upload_link`` - link do wysłania pliku.

Narzędzia korzystają z tych samych zapytań, uprawnień i formularzy co strona. Klient nie zobaczy więc szkiców zespołu ani niepublicznych wydarzeń. Ten sam list lub zgłoszenie wysłane ponownie w ciągu 10 minut nie tworzy duplikatu.

Przez asystenta nie da się zmienić danych konta, hasła, 2FA ani uprawnień w sprawie.

Formatowanie
------------

``create_case`` i ``add_letter`` przyjmują tekst w Markdownie. Lista, pogrubienie, nagłówek czy link w liście wyglądają tak jak po użyciu edytora na stronie. Znaczniki HTML wpisane w tekście są pokazywane jako zwykły tekst. Opis nowej sprawy jest formatowany tak jak w formularzu, czyli tylko przy włączonym ``DJANGO_RICH_TEXT_ENABLED``.

Pliki
-----

``create_case`` i ``add_letter`` przyjmują pliki na dwa sposoby:

* ``attachments`` - w samym wywołaniu, w base64, łącznie do 10 MB. Dla programów, które same kodują plik.
* ``upload_ids`` - do 50 MB na plik. ``create_upload_link`` daje jednorazowy adres, na który wystarczy wysłać plik: ``curl -T skarga.pdf ADRES``. Model nie musi przepisywać treści pliku.

Do zespołu plik trafia dopiero z listem. Niewykorzystane pliki są usuwane po dwóch godzinach. Linki do wysłania i pobrania działają 15 minut bez logowania i przestają działać razem z dostępem do konta lub sprawy.

Zasady dostępu
--------------

* Konta zespołu (``is_staff``, ``is_superuser``, ``cases.can_view_all``) nie mogą łączyć aplikacji.
* Token musi być wydany dla adresu ``/mcp``. Sesja z przeglądarki nie wystarcza.
* Token dostępu działa godzinę, token odświeżania 30 dni od ostatniego użycia. Zmiana hasła, zablokowanie konta i odłączenie aplikacji kończą dostęp od razu.
* Użytkownik widzi i odłącza aplikacje na stronie „Połączone aplikacje” w profilu.
* Limity ``mcp_request``, ``mcp_write`` i ``mcp_upload`` są w ``ACCOUNT_RATE_LIMITS``.
* Log ``poradnia.mcp`` zawiera narzędzie, numer użytkownika, aplikację, numer sprawy i wynik, bez treści. Wynik to:

  * ``ok`` - wykonane,
  * ``invalid`` - złe parametry,
  * ``denied`` - brak takiej sprawy, listu lub pliku albo brak dostępu,
  * ``limited`` - przekroczony limit,
  * ``refused`` - inna odmowa, na przykład błędny załącznik lub plik bez odczytanego tekstu,
  * ``failed`` - błąd serwera.

Włączenie
---------

#. Ustaw ``MCP_ENABLED=True``. ``MCP_CLIENT_HOSTS`` (domyślnie ``claude.ai``) to lista hostów, których aplikacje mogą prosić o dostęp.
#. Uruchom migracje. Tworzą tabele ``allauth.idp.oidc`` i zadania usuwające wygasłe tokeny i niewykorzystane pliki.
#. Serwer proxy musi przekazywać do aplikacji ``/mcp``, ``/identity/`` i ``/.well-known/`` oraz nagłówek ``Authorization``. Limit wielkości żądania musi pozwalać na 15 MB pod ``/mcp`` i 50 MB pod ``/mcp/upload/``.
#. Poradnia musi mieć dostęp przez HTTPS do hostów z ``MCP_CLIENT_HOSTS``, bo stamtąd pobiera opis łączonej aplikacji. Domyślnie to tylko ``https://claude.ai``.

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
