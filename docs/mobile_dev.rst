Mobile development on Windows
=============================

Start Docker Desktop with Linux containers enabled. The local Compose override
uses the ``!override`` tag, which requires Docker Compose 2.24.4 or newer.
Run the following PowerShell commands from the repository root.

First run
---------

.. code-block:: powershell

    docker info
    docker compose version
    $files = @('-f', 'docker-compose.yml', '-f', 'docker-compose.local.yml')
    docker compose @files config --quiet
    docker compose @files build web gulp maildump
    docker compose @files up -d db rabbitmq maildump
    docker compose @files run --rm --no-deps web wait-for-it db:3306 -t 120 --strict
    docker compose @files run --rm --no-deps web python manage.py collectstatic --no-input
    docker compose @files run --rm --no-deps gulp
    docker compose @files up -d web
    docker compose @files logs -f web

Wait for Django to finish its migrations and report that the development
server is listening. Open the `original UI <http://localhost:8000/>`_,
the `mobile UI <http://localhost:8000/mobile/>`_, and the
`Maildump inbox <http://localhost:1080/>`_. Ctrl+C leaves the log view.
The override exposes the web server on port 8000, so a phone on the same
network can open ``http://<computer-LAN-IP>:8000/mobile/``. Maildump is bound to
loopback, and MySQL and RabbitMQ use named volumes without published ports.
Turnstile and mandatory staff MFA are disabled in this local configuration.
Gulp installs its Linux dependencies in a separate volume, so it can build
even when the checkout also contains a Windows ``node_modules`` directory.
Use synthetic cases and attachments.

In the same PowerShell session, set the Django Sites domain for generated
activation links.

.. code-block:: powershell

    docker compose @files exec web python manage.py shell -c "from django.contrib.sites.models import Site; Site.objects.filter(pk=1).update(domain='localhost:8000', name='Poradnia local')"

If an email link starts with ``https://``, open its path on
``http://localhost:8000``. The development server serves HTTP.

Smoke test
----------

1. In a private browser window, enable a 390 px-wide mobile viewport.
   Open ``/mobile/`` and choose **Zgłoś sprawę**.
2. Submit a synthetic question with a unique ``example.com`` address and a
   small image. Check the on-screen confirmation and the activation email in
   Maildump.
3. Open the mobile activation link and set a password. Verify you land in
   **Moje sprawy** and can see the case title, status, and attachment.
4. Open the case, choose **Odpowiedz**, send a reply, and reload the case.
   Confirm that the reply appears in the conversation.
5. In a private window, use ``/mobile/logowanie/`` and **Nie pamiętasz hasła?**.
   Open the reset link in Maildump, set a password, and sign in again.
6. Repeat at 320 px and with the built-in WCAG mode. Check keyboard focus,
   form errors, and that long case subjects fit without horizontal scrolling.

Iteration
---------

Django reads the templates from the mounted checkout. After changing Sass,
rebuild the styles and reload the browser.

.. code-block:: powershell

    docker compose @files run --rm --no-deps gulp

Run ``docker compose @files ps -a`` and
``docker compose @files logs --tail=100 web db`` if startup fails.
Stop the stack with ``docker compose @files stop``. Local data remains
available for the next run.

Staging performance checks
--------------------------

Use an extension-free Chrome profile and sign in to a test account before
auditing the mobile case list. Use the same cases and viewport when comparing runs.
Check the mobile home page separately for public-page SEO.

Production settings compress mobile HTML when the client accepts gzip.
The deployment gateway serves static files independently of Django. After
deploying to staging, check the Content-Encoding and Cache-Control headers
on a mobile stylesheet and script. Configure gzip or Brotli for static CSS and JS
at the gateway if needed. Use a short cache lifetime for URLs without a content
hash and reserve long-lived immutable caching for fingerprinted assets.
