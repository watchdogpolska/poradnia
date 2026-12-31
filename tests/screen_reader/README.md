# Screen reader checks

Runs real Orca with real Firefox, presses keys and compares what Orca says with
what the person has to hear. axe checks the HTML; this checks that a change on
the page is really announced, for example that a window has opened.

Orca writes the text to a file instead of speaking (`orca-customizations.py`).
A passing scenario does not replace a person who uses a screen reader.

## Running

Start the app with sample data as in `tests/wcag/README.md`, then:

```bash
docker build -t screen-reader tests/screen_reader
docker run --rm --network container:$(docker compose ps -q web) --shm-size 1g \
  -e A11Y_SEED_PASSWORD="$A11Y_SEED_PASSWORD" screen-reader
```

In CI it is the `Screen reader` workflow. It runs only for pull requests that
change the paths listed there.

## Adding a scenario

Add a function to `scenarios.py` and to the list `SCENARIOS`. Compare only the
words that matter, because the rest depends on the version of Orca. When a phrase
is missing, the error shows everything that was said.
