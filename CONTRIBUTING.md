# Contributing

Setup is described in [docs/getting_up.rst](docs/getting_up.rst). This file
collects the conventions that reviews and CI rely on.

## Branches and pull requests

- Branch from `dev` unless the maintainers ask for another base.
- Keep one topic per pull request. Move unrelated changes, such as development
  tooling, to a pull request of their own.
- In the description, say what changed for users and how you checked it.

## Language

- Write code, comments, commit messages and user-facing source strings in
  English.
- Wrap user-facing strings in gettext (`{% trans %}`, `{% blocktrans %}`,
  `gettext`, and `gettext_lazy` for anything evaluated at import time).
- Add the Polish text to the `django.po` file of the app, or in
  `poradnia/templates/locale/` for shared templates and `config/`.
- All catalogs are merged, including those of installed packages. If a common
  string such as "Close" or "Any date" already has another translation, use a
  more specific string or a `context`.
- Run `docker compose run --rm web python manage.py compilemessages` and commit
  the `.mo` files with the `.po` files. Neither CI nor the Docker image compiles
  them, so a missing `.mo` shows English text to users.
- Static scripts do not use gettext. Pass their texts from the template in
  `data-*` attributes.
- Editorial texts that staff can change (`tinycontent`) and legal pages stay in
  Polish.

## Code

- Run `make lint-all` before pushing.
- Keep tests in the app they cover. `poradnia/utils/tests/` is only for code
  shared between apps.
- Give a view its own class instead of branching on the URL inside a shared one,
  and cover its query count with `assertNumQueries`.
- Leave response compression to the reverse proxy.
- Every request runs in one transaction (`ATOMIC_REQUESTS`):
  - A view that calls an external service while the user waits (n8n or another
    HTTP API) needs `@transaction.non_atomic_requests`. On a class use
    `@method_decorator(transaction.non_atomic_requests, name="dispatch")`.
  - Send mail with `send_after_commit()`, as `TemplateMailManager` does.
  - Queue Celery tasks in `transaction.on_commit()`.
  - Test the order of these steps and their failures with `TransactionTestCase`,
    as `TestCase` never commits. In a `TestCase` mail goes out at once.

## Styles and scripts

- Edit the sources listed in [gulpfile.js](gulpfile.js), in `poradnia/assets/`
  and in some apps, not the files gulp builds from them in `poradnia/static/`.
  A few scripts have no source there and are edited in place, such as
  `poradnia/static/js/donate_popup.js`.
- Run `make gulp` and commit the built files. CI rebuilds them and fails when
  they differ.
- Git treats `poradnia/static/` as binary, so line endings matter.
  [.gitattributes](.gitattributes) sets LF for every checkout, also on Windows.

## Accessibility

- Every change must also work in the accessibility mode. See
  [tests/wcag/README.md](tests/wcag/README.md).
- Add new kinds of pages to `tests/wcag/playwright/sample.js`.
- If the default output changes, run `make wcag-baseline` and commit the result.
  Capture on Linux or in the Playwright Docker image. Fonts on other systems
  change the recorded column widths.
- When a control is renamed or moved, update the accessibility statement in
  `poradnia/templates/pages/accessibility_statement.html`.
