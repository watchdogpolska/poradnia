Środowisko deweloperskie w systemie Windows
===========================================

Uruchom Docker Desktop w trybie kontenerów linuksowych. Otwórz PowerShell
w głównym katalogu repozytorium i sprawdź, czy Docker działa. Znaczniki
``!override`` i ``!reset`` wymagają Docker Compose w wersji co najmniej 2.24.4.

.. code-block:: powershell

    docker info
    docker compose version

Końce linii
-----------

Sklonuj repozytorium z końcami linii LF:

.. code-block:: powershell

    git clone -c core.autocrlf=false https://github.com/watchdogpolska/poradnia.git

Git for Windows domyślnie zamienia je na CRLF. Gulp przenosi wtedy CRLF ze
źródeł do zbudowanych plików w ``poradnia/static``, a Git pokazuje je jako
zmienione, choć różnią się tylko końcami linii. W istniejącym klonie zatwierdź
lub odłóż swoje zmiany i pobierz pliki ponownie:

.. code-block:: powershell

    git config core.autocrlf false
    git rm -r --cached --quiet .
    git reset --hard

Konfiguracja Docker Compose
---------------------------

Zalecamy ustawienie ``COMPOSE_FILE`` w pliku ``.env`` w głównym katalogu
repozytorium. Utwórz plik, jeśli jeszcze nie istnieje. W systemie Windows
oddziel nazwy plików średnikiem (``;``)::

    COMPOSE_FILE=docker-compose.yml;docker-compose.local.yml

W systemach Linux i macOS separatorem jest dwukropek (``:``)::

    COMPOSE_FILE=docker-compose.yml:docker-compose.local.yml

Dzięki temu ``docker compose`` oraz cele Makefile, które nie podają plików
jawnie, automatycznie uwzględnią lokalną konfigurację. W systemie Windows
``make`` jest opcjonalny. Na przykład zamiast ``make build`` możesz wykonać
``docker compose build``, a zamiast ``make stop`` — ``docker compose stop``.

Pierwsze uruchomienie
---------------------

Sprawdź konfigurację, zbuduj obrazy i uruchom usługi w podanej kolejności:

.. code-block:: powershell

    docker compose config --quiet
    docker compose build web gulp maildump
    docker compose up -d db rabbitmq maildump
    docker compose run --rm --no-deps web wait-for-it db:3306 -t 120 --strict
    docker compose run --rm --no-deps web python manage.py collectstatic --no-input
    docker compose run --rm --no-deps gulp
    docker compose up -d web
    docker compose logs -f web

Poczekaj, aż Django zakończy migracje i wyświetli komunikat o uruchomieniu
serwera. Naciśnij ``Ctrl+C``, aby zakończyć podgląd logów. Usługi nadal
działają w tle. Otwórz `Poradnię <http://localhost:8000/>`_ i
`skrzynkę Maildump <http://localhost:1080/>`_.

Dostęp z sieci lokalnej
-----------------------

Docker publikuje port 8000 usługi ``web`` na wszystkich interfejsach
(``0.0.0.0``). Na innym urządzeniu w tej samej sieci LAN otwórz
``http://<adres-IP-komputera>:8000/``. Adres IPv4 aktywnej karty sieciowej
sprawdzisz poleceniem ``ipconfig``. Zapora systemu Windows może blokować
połączenia przychodzące.

Korzystaj wyłącznie z zaufanej sieci oraz fikcyjnych danych i załączników.
Lokalna konfiguracja wyłącza Turnstile, wymóg uwierzytelniania
wieloskładnikowego dla personelu i indeksowanie podobnych spraw.
Skrzynka Maildump jest dostępna tylko na tym komputerze. Docker nie publikuje
portów MySQL, RabbitMQ ani Gulp.

Odnośniki w wiadomościach e-mail
--------------------------------

Ustaw domenę w Django Sites, aby odnośniki aktywacyjne prowadziły do
lokalnej instancji Poradni:

.. code-block:: powershell

    docker compose exec web python manage.py shell -c "from django.contrib.sites.models import Site; Site.objects.filter(pk=1).update(domain='localhost:8000', name='Poradnia local')"

Serwer deweloperski obsługuje HTTP. Jeśli odnośnik w wiadomości zaczyna się
od ``https://``, otwórz go pod adresem ``http://localhost:8000``, zachowując
ścieżkę i parametry odnośnika.

Codzienna praca
---------------

Django odczytuje szablony bezpośrednio z zamontowanego katalogu projektu.
Po zmianie plików Sass przebuduj style i odśwież stronę w przeglądarce:

.. code-block:: powershell

    docker compose run --rm --no-deps gulp

Gulp instaluje zależności linuksowe w osobnym wolumenie, dzięki czemu
możesz zachować katalog ``node_modules`` utworzony w systemie Windows.
Polecenie ``make gulp`` dodatkowo uruchamia ``collectstatic`` przed
wykonaniem zadania Gulp i po jego zakończeniu.

W razie problemów z uruchomieniem sprawdź stan kontenerów i ostatnie wpisy
w logach:

.. code-block:: powershell

    docker compose ps -a
    docker compose logs --tail=100 web db

Zatrzymaj usługi poleceniem ``docker compose stop``. Dane MySQL i RabbitMQ
pozostaną w nazwanych wolumenach. Aby wznowić pracę, wykonaj
``docker compose up -d web maildump``. Compose uruchomi też MySQL i RabbitMQ.
