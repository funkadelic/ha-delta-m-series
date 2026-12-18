# Contributing to Delta M-Series

To report a problem, open an issue at https://github.com/funkadelic/ha-delta-m-series/issues with your Delta M-Series and Home Assistant versions, your inverter model, how Home Assistant reaches it (a Bluetooth adapter or an ESPHome Bluetooth proxy), and a debug log. Remove the inverter's serial number and Bluetooth address from the log first.

## Setting up

You need Python 3.14.

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-test.txt
.venv/bin/pip install pre-commit && .venv/bin/pre-commit install
```

The pre-commit hook installs Vale and syncs its styles on its first run.

`requirements-test.txt` is what CI installs. It pins one exact Home Assistant release through `pytest-homeassistant`. Don't loosen it to `>=`, or pip is free to resolve another Home Assistant release and the suite tests the wrong one.

## Checks

Run these before you push. CI runs the same commands:

```bash
.venv/bin/pytest                                         # 100% line and branch coverage
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy                                           # strict
```

The pre-commit hook runs ruff and Vale on every commit. ruff can rewrite files under you; stage them again and recommit.

## What CI runs

These checks run on every pull request. The four marked required must pass before a merge.

| Check | What it does |
| --- | --- |
| `test` (required) | Installs `requirements-test.txt`, then runs ruff, mypy and pytest, and uploads coverage and test results to Codecov. |
| `sonar` | Runs a SonarQube scan after `test`. It skips pull requests from forks and Dependabot, and pull requests that touch nothing Sonar reads. |
| `validate` (required) | Runs Home Assistant's hassfest on the manifest, translations and structure. |
| `validate-hacs` (required) | Runs HACS's own repository validation. |
| `pr-title` (required) | Checks the title is a Conventional Commit whose subject starts with a lowercase letter and doesn't end with a period. |
| pre-commit.ci | Runs the local pre-commit hooks, except Vale. |

hassfest and HACS validation also run once a day against `main`, so a new rule in either tool shows up even when nobody has pushed.

Merging to `main` runs release-please, which keeps a release pull request open with the next version and changelog. Merging that pull request publishes the release and attaches `delta_m_series.zip`, the file HACS installs. To try a build on real inverters first, run the **Pre-release (beta)** workflow with your branch selected.

## Scripts

The files in `scripts/` are tools the author runs on a PC, not part of the integration. They need `bleak`, the Python Bluetooth LE library (`pip install bleak`), and `delta_ble_hold.py` also needs `protocol.py` beside it. They send only read requests captured from the M Professional app.

The scripts have only been run on Windows so far. They use only portable `bleak` calls, so other platforms should work with these differences:

- On Windows, run them with `py` or `python`, as each script's usage lines show.
- On Linux, run them with `python3`. They need BlueZ and a working Bluetooth adapter.
- On macOS, run them with `python3` and allow your terminal to use Bluetooth when asked. macOS hides Bluetooth addresses, so find inverters by name (`M4-TL-US`), not by address.
- WSL has no Bluetooth access, so run the scripts from Windows.

## Writing tests

- Use the `pytest-homeassistant` fixtures and real `homeassistant` imports. Don't hand-mock Home Assistant classes.
- Build protocol tests from frames captured from the app, so the tests check the real framing.
- The allowlist test compares every request to captured bytes. A request that isn't in the capture fails it.
- Serial numbers in tests are synthetic. Never commit a real one.

CI doesn't run mutation testing. Run it by hand from the activated venv, since mutmut calls `mypy` by name. Leave out the module pattern to run the whole integration:

```bash
. .venv/bin/activate
pip install --group mutation
mutmut run --max-children 4 'custom_components.delta_m_series.<module>.*'
mutmut results
```

mutmut copies only the integration, the tests and the files in `also_copy` under `[tool.mutmut]` in `pyproject.toml` into `mutants/`. If a test reads another repo-root file, add the file there. mutmut keeps old results, so delete `mutants/` after changing the config, or after renaming or removing a test.

## Code rules

- Keep integration modules under `custom_components/delta_m_series/` to about 200 lines. Split early.
- No blocking I/O in the event loop. ruff's `ASYNC` rules catch the common cases.
- Log with a module-level `_LOGGER` and lazy `%s` formatting.
- Never add a generic send path or any request outside `READS`. The inverter has no authentication, so a wrong frame could change its settings.

## Pull requests

- Branch from `main` and open the pull request as a draft until it is ready.
- The title must be a Conventional Commit using `feat`, `fix`, `perf`, `refactor`, `docs`, `test`, `build`, `ci` or `chore`. release-please builds the changelog and the version number from the squashed title.
- Keep each pull request to one change.
- Don't edit the version in `manifest.json` or add release tags. release-please does both.
