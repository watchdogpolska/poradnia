# Contributing

Setup is described in [docs/getting_up.rst](docs/getting_up.rst). This file
collects the conventions that reviews and CI rely on.

## Before you start

- Branch from `dev` unless the maintainers ask for another base.
- Ask in an issue before you build a large new feature, or anything that changes
  who can reach client data, sends it to another service or may need a change of
  the privacy policy. Such a change needs a decision from the organisation, not
  only a code review.
- Also ask before you replace a control that people use every day. Keep the way
  they work with it now, or agree on the change first.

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

- Give a view its own class instead of branching on the URL inside a shared one.
- Put texts used in more than one place, such as the footer or the donation
  popup, in one shared template.
- Letters are cleaned in `sanitize_html` and Markdown in `format_text`. Keep
  their rules in step, and do not edit the cleaned HTML with regular expressions.
- Before you change a condition, search for every place that checks the same
  thing, including templates and the admin. Move it to one property or method
  instead of changing the copies.
- Before you limit who can open a page or a file, search for every place that
  links to it. Form widgets count too: a file field shows a link to the current
  file.
- Files that Django sends itself need a `Cache-Control` header if a page shows
  them often. Use `private` when only some users may see them.
- When you change who passes a condition, check what it means for clients, for the
  team and for superusers separately, not only for the group you had in mind.
- A view that signs users in must not let the team skip two-factor
  authentication. `login()` from Django does not record how the user signed in, so
  the middleware that requires the second factor does not see it. Let the team
  sign in through allauth.
- When you filter untrusted input, allow what is safe instead of blocking what is
  known to be bad, and check the whole value. Add tests that try to get around it.
- Where the code relies on how a library works inside, add a comment and a test
  that fails when the library changes.
- When some tests need a different setting, use `@override_settings` or a shared
  mixin. If all of them need it, name the condition once in
  `config/settings/common.py` instead of checking `sys.argv` in several places.
- Add only libraries that are widely used and actively maintained. Pin a version
  released at least two weeks ago.
- Leave response compression to the reverse proxy.
- When the documentation gives commands that discard uncommitted changes, such as
  `git reset --hard`, put the step that saves them in the same block. People copy
  the block without reading the text above it.

## Data, mail and background tasks

- When a rule changes, check what happens to existing accounts, cases and
  letters, not only new ones. If you have no access to production data, put a
  read-only query in the description and ask a maintainer to run it.
- Do not silently stop a message that users receive. Send something in its place
  or explain in the description why nothing is needed.
- If something goes differently than the user expects, tell the person who can act
  on it. Log the rest, without showing internal details.
- A page for people who are not logged in must look the same whether or not an
  account exists, also when something fails.
- Every request runs in one transaction (`ATOMIC_REQUESTS`):
  - A view that calls an external service while the user waits (n8n or another
    HTTP API) needs `@transaction.non_atomic_requests`. On a class use
    `@method_decorator(transaction.non_atomic_requests, name="dispatch")`.
  - Send mail with `send_after_commit()`, as `TemplateMailManager` does.
  - Queue Celery tasks in `transaction.on_commit()`.
- Give every request to another service a timeout. In a Celery task, the slowest
  case for all requests together must fit in the time limit of the task. Count
  the connect and read timeouts, not only the longer one.
- In a Celery task with a soft time limit, put `except SoftTimeLimitExceeded: raise`
  before `except Exception`, which would otherwise hide it.
- When a task can stop before it has gone through everything, change the order
  between runs, so that it does not always leave out the same items. Return what
  it managed to do and tell the administrators (`mail_admins`) what is left.

## Tests

- Keep tests in the app they cover. `poradnia/utils/tests/` is only for code
  shared between apps.
- Test the path users take. Let the library or the form create the data instead
  of creating the expected state by hand, and use input as the real source writes
  it, such as HTML from TinyMCE or an e-mail from Outlook.
- Cover the query count of a new view with `assertNumQueries`.
- A test that nothing happens also passes when it checks nothing. Add one next to
  it where the same thing does happen.
- Check the values that are sent or saved, not only that a request went out or a
  row appeared.
- If you compared the behaviour before and after a change by hand, add a test for
  the part that could break, so that CI checks it next time.
- `TestCase` never commits. Mail goes out at once there, but use
  `captureOnCommitCallbacks` for other callbacks, and `TransactionTestCase` for
  the order of these steps and their failures.

## Continuous integration

- What needs the database starts when the database reports that it is ready:
  `depends_on` with `condition: service_healthy`, or `docker compose up --wait`.
  Do not wait a fixed time or count on earlier steps taking long enough. A cache
  makes them faster.
- Save caches only on a push to a branch that pull requests target, and only read
  them in pull requests (`actions/cache/restore`). What a pull request saves is
  visible only to itself, but takes space from the limit of the whole repository.
- Before you add a cache, check how much of the limit is used in this repository.
  A fork starts empty, so it does not show the problem.
- Do not let the image build depend on files inside an installed package. A new
  version can move them, so use `rm -rf` for what may be missing.
- When a script shows its output only at the end, for example because it runs
  several checks at once, give each of them a time limit (`timeout 15m ...`).
  Otherwise nothing is shown when one of them hangs.

## Styles and scripts

- Edit the sources listed in [gulpfile.js](gulpfile.js), in `poradnia/assets/`
  and in some apps, not the files gulp builds from them in `poradnia/static/`.
  A few scripts have no source there and are edited in place, such as
  `poradnia/static/js/donate_popup.js`.
- Run `make lint-all` first, then `make gulp`, and commit the built files. CI
  rebuilds them and fails when they differ, also when pre-commit.ci reformats a
  source after your push.
- Wrap a script that is loaded on its own in `(() => { ... })();`, so that its
  names do not become global.
- Show and accept dates as `DD.MM.YYYY HH:MM`, whatever the language of the
  browser. Do not use controls whose look or format the browser decides, such as
  `datetime-local`.
- A form field with a fixed format lists it in its own `input_formats`. The default
  ones follow the active language. Test the field with `translation.override("en")`.
- Git treats `poradnia/static/` as binary, so line endings matter.
  [.gitattributes](.gitattributes) sets LF for every checkout, also on Windows.

## Accessibility

- Every change must also work in the accessibility mode. See
  [tests/wcag/README.md](tests/wcag/README.md).
- Go through a new or changed control with the keyboard only, in Firefox as well
  as in Chromium.
- Go through a new kind of control, such as a calendar or an editor, with a real
  screen reader, for example NVDA or Orca. Scripts and axe do not show what the user
  hears. Write the result in the description, also what does not work.
- Add new kinds of pages to `tests/wcag/playwright/sample.js`.
- If the default output changes, run `make wcag-baseline` and commit the result.
  Capture on Linux or in the Playwright Docker image. Fonts on other systems
  change the recorded column widths.
- When a control is renamed or moved, or a fix removes or narrows a problem listed
  there, update the accessibility statement and its review date in
  `poradnia/templates/pages/accessibility_statement.html`.

## Pull requests

- Run `make lint-all` before pushing.
- Keep one topic per pull request. Move unrelated changes, such as development
  tooling, to a pull request of their own.
- Keep a pull request as one commit on top of the current `dev`, also after you
  fix the remarks of a review. Squash your commits, for example with
  `git reset --soft origin/dev`, check that the files did not change, and push with
  `--force-with-lease`. Then say in a comment what changed since the last review.
- If you move a remark from a review to another pull request, link to it.
- Put a commit that only reformats files in a pull request of its own and ask for
  a merge commit instead of a squash. Then its hash stays the same and can be
  added to `.git-blame-ignore-revs`.
- When a pull request about tests, CI or tooling also changes how the application
  works, say so in the title or at the start of the description, so that it is
  not missed in the release notes.
- When another merged pull request changed the built files or added a migration to
  the same app, merge `dev`, run `make gulp` again and renumber your migration.
- In the description, say:
  - what changed for users,
  - what gets worse or stops working, however small,
  - what the deployment needs: a new image, a migration or a changed setting,
  - how you checked it. For speed, give the settings you measured with and ask
    for the production ones, as they can change the result.
