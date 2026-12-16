# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Scratch / Output Directory

`tmp/` is gitignored and available as a working directory for temporary/ephemeral files or persistent outputs not worth tracking with git (e.g., analysis results, profiling data, scratch scripts).

## Project Overview

A Home Assistant custom integration for CAME Domotic devices. Distributed via HACS (Home Assistant Community Store). Built from the `integration_blueprint` / cookiecutter template.

- **Domain**: `came_domotic`
- **IoT class**: `local_push` — communicates with a local CAME Domotic server via long polling. The only exception is the ping coordinator, which uses interval-based polling to monitor server reachability
- **Multiple config entries**: supports multiple instances (e.g., different local devices)
- **API layer**: `api.py` is a wrapper around the `aiocamedomotic` library (not direct HTTP calls).
- **aiocamedomotic docs**: Fetch the up-to-date API reference from these remote URLs:
  - Overview: `https://raw.githubusercontent.com/camedomotic-unofficial/aiocamedomotic/refs/heads/main/llms.txt`
  - Full reference: `https://raw.githubusercontent.com/camedomotic-unofficial/aiocamedomotic/refs/heads/main/llms-full.txt`
    Always consult these when working with `aiocamedomotic` usage in `api.py` or anywhere else in the integration.

## Commands

### Run all tests

```bash
pytest --timeout=9 --durations=10 -p no:sugar tests
```

### Run a single test file or test

```bash
pytest tests/test_api.py
pytest tests/test_api.py::test_function_name
```

### Run tests with coverage report (as configured in setup.cfg)

```bash
pytest --durations=10 --cov-report term-missing --cov=custom_components.came_domotic tests
```

Coverage is configured to fail under 100% (`setup.cfg [coverage:report]`).

### Install dependencies

```bash
pip install -r requirements_test.txt
```

### Linting (pre-commit)

```bash
pre-commit run --all-files
```

Uses **ruff** (formatter + linter), **mypy** (type checking), **bandit** (security), **codespell** (spelling), and **prettier** (JSON/YAML). Configured in `pyproject.toml` and `.pre-commit-config.yaml`.

## Architecture

### Integration entry point flow

1. User configures via UI (`config_flow.py` -> `CameDomoticFlowHandler`)
2. `__init__.py:async_setup_entry` creates the API client and coordinator, stores them in `entry.runtime_data`
3. Coordinator performs an initial full fetch (`_async_update_data()`), then a background long-poll task (`_async_long_poll_loop()`) receives incremental updates from the server and pushes them to entities via `async_set_updated_data()`
4. Platforms register entities that read from `coordinator.data`

### Platforms (10)

`binary_sensor`, `camera`, `climate`, `cover`, `image`, `light`, `scene`, `select`, `sensor`, `switch`

### Key modules (`custom_components/came_domotic/`)

- **api.py** - Client wrapping the `aiocamedomotic` library to talk to the local CAME Domotic server. Custom exception hierarchy: `CameDomoticApiClientError` -> `CameDomoticApiClientCommunicationError` / `CameDomoticApiClientAuthenticationError`. Includes `async_get_updates()` for long-polling.
- **coordinator.py** - `CameDomoticDataUpdateCoordinator` — push-based `DataUpdateCoordinator` subclass (no `update_interval`). `_async_update_data()` for initial/full fetch (feature-gated), `_async_long_poll_loop()` for incremental updates via background task. Merges partial updates via `_merge_updates()`. Translates API errors to `ConfigEntryAuthFailed` / `UpdateFailed`. An empty `UpdateList` is the normal idle result; any other poll error backs off `RECONNECT_DELAY` and triggers a full resync. Only one long-poll task runs per coordinator (`start_long_poll()` waits for a still-cancelling task). Recycles the API session (`api.async_reconnect()`) after `SESSION_RECYCLE_THRESHOLD` long-poll calls to keep sessions fresh.
- **ping_coordinator.py** - `CameDomoticPingCoordinator` — polling-based coordinator that monitors server reachability via `async_ping()`, adjusting its interval between connected (`PING_UPDATE_INTERVAL`) and disconnected (`PING_UPDATE_INTERVAL_DISCONNECTED`) cadences. Drives the long-poll lifecycle (stop on disconnect, restart on recovery).
- **entity.py** - Two base `CoordinatorEntity` subclasses: `CameDomoticEntity` (gateway-level, common attributes) and `CameDomoticDeviceEntity` (per-device, with floor/room topology area resolution via `_get_suggested_area()`). Both check `coordinator.server_available` in their `available` property.
- **models.py** - Data models: `CameDomoticServerData` (holds all device data dicts fetched from the server), `PingResult` (connected + latency).
- **services.py** - Service actions for user management (add/delete user, change password) exposed to the HA service registry.
- **validation.py** - Plausibility checks (`plausible_temperature()` -50..100 °C, `plausible_humidity()` 0..100 %, `plausible_pressure()` 300..1100 hPa) that turn out-of-range readings into `None`, so entities report `unknown`. A second safety net: aiocamedomotic (>= 1.17.1) already returns `None` for unavailable (`0xEEEE`) or missing analog readings of any unit.
- **config_flow.py** - Setup flow (user step, DHCP discovery, reconfigure, reauth)
- **const.py** - Domain name, defaults, long-poll constants (`RECONNECT_DELAY`, `UPDATE_THROTTLE_DELAY`; the server window and HTTP timeout use the aiocamedomotic defaults), session recycling (`SESSION_RECYCLE_THRESHOLD`), ping constants (`PING_UPDATE_INTERVAL`, `PING_UPDATE_INTERVAL_DISCONNECTED`), and `hash_keycode()` helper.

### Adding a new device type platform

Pattern for adding new platforms:

1. Add `async_get_<device_type>()` method to `api.py` (same `_translate_errors` decorator pattern)
2. Add a field to `CameDomoticServerData` in `models.py`
3. Include the fetch in `coordinator._async_update_data()` (feature-gated via `server_info.features`)
4. Handle `DeviceType.<TYPE>` in `coordinator._merge_updates()`
5. Create platform file with entities reading from `coordinator.data`
6. Add platform to `PLATFORMS` list in `__init__.py`

### Type alias

`CameDomoticConfigEntry = ConfigEntry[RuntimeData]` — used throughout for typed access to `entry.runtime_data.coordinator`.

### Testing patterns

- Tests use `pytest-homeassistant-custom-component` which provides HA test fixtures
- `conftest.py` defines shared fixtures: `bypass_get_data` (mocks API success), `error_on_get_data` (simulates comm error), `auth_error_on_get_data` (simulates auth error)
- `asyncio_mode = auto` in `setup.cfg` — all async tests run automatically without `@pytest.mark.asyncio`
- Config entries in tests are created via `MockConfigEntry` from the HA test helpers

## Documentation

`docs/came_domotic.markdown` is the complete user-facing documentation (written in the Home Assistant integration docs format). **Whenever you add or change a user-facing feature — new entities/platforms, service actions, config flow steps, attributes, or behavior — update this file in the same PR.** Cover the same aspects the existing sections do: what the feature does, its entities/attributes, action parameters (with a YAML example for non-trivial actions), and any limitations or irreversibility warnings. Also check whether the README's feature table or service actions summary needs the same update.

## Home Assistant contributors blog review

Deprecations and breaking changes in HA core are announced on the contributors blog (`https://contributors.home-assistant.io/blog/`). Run `/ha-blog-review` (skill in `.claude/skills/ha-blog-review/`) to review new posts. Each post gets a verdict in `.claude/skills/ha-blog-review/ledger.json`, managed by `scripts/ha_blog.py`. The `ha-blog-reminder` workflow opens a reminder issue monthly when posts are missing from the ledger or `action-needed`/`watch` entries are still open. When raising the minimum HA version in `hacs.json`, check `python scripts/ha_blog.py open`: several `watch` items are waiting on that bump.

## Logging

- Every module with meaningful logic has `_LOGGER = logging.getLogger(__name__)` (except `api.py` which uses `__package__` to log under the integration domain)
- **DEBUG**: routine operations (connection attempts, data fetches, entity setup, coordinator init)
- **INFO**: significant lifecycle events (setup complete, unload complete, config entry created/updated)
- **WARNING**: recoverable issues (auth failures, missing zones, unload failures)
- Never log credentials (passwords, usernames). Only log host addresses for connection context.
- Avoid double-logging errors that are caught and re-raised — log before re-raising only when the context would otherwise be lost

## Branching, PRs & Releases

### Starting new work

Before starting any new feature, fix, or dependency upgrade, make sure you are working on top of the latest `main`:

1. Run `git fetch origin main` to get the current state of the remote.
2. **If on `main`**: pull (`git pull`) so it's up to date, then create the new branch from it.
3. **If already on a development branch** (e.g., the session starts on one): stay on it, but check whether `origin/main` has moved ahead (`git log --oneline HEAD..origin/main`). If it has, report the new commits to the user and ask whether to rebase/merge `main` into the branch before continuing — new upstream work may overlap with or already implement what's being planned.

This avoids building work on a stale base (e.g., re-implementing something already merged last week).

### Branch naming

Use descriptive kebab-case names: `add-fan-entity`, `fix-cover-tilt`, `bump-aiocamedomotic-1.11.0`.

### PR titles

PR titles become the release changelog — write them from a **user's perspective**. They should describe the visible change, not the implementation.

- **Good**: "Add fan speed control for climate entities"
- **Good**: "Fix cover tilt position not updating after reboot"
- **Bad**: "Update climate.py"
- **Bad**: "Fix #123"
- **Bad**: "Refactor coordinator merge logic" → OK only if labeled `refactoring` (excluded from changelog)

### Attribution

NEVER mention Claude, Claude Code, Anthropic, or AI assistance in commit messages, PR titles, PR descriptions, PR comments, or any other git/GitHub content. No `Co-Authored-By` lines, no "Generated with Claude Code" footers, no AI references of any kind.

### PR labels

Every PR must have exactly one of these labels (used by `.github/release.yml` to categorize changelog entries):

| Label           | When to use                        | Shown in changelog?      |
| --------------- | ---------------------------------- | ------------------------ |
| `enhancement`   | New user-facing feature            | Yes — "New Features"     |
| `bug`           | Bug fix                            | Yes — "Bug Fixes"        |
| `breaking`      | Breaking change or removal         | Yes — "Breaking Changes" |
| `performance`   | Performance improvement            | Yes — "Performance"      |
| `dependencies`  | Dependency bumps                   | Yes — "Dependencies"     |
| `documentation` | Docs changes                       | Yes — "Documentation"    |
| `refactoring`   | Internal refactor, tests, or style | Yes — "Other Changes"    |
| `ci`            | CI/workflow changes                | No (excluded)            |

### Creating a release

Trigger the Release workflow (`.github/workflows/release.yml`) via CLI or GitHub UI:

```bash
gh workflow run release.yml -f bump=patch   # bug fixes, dependency bumps
gh workflow run release.yml -f bump=minor   # new features
gh workflow run release.yml -f bump=major   # breaking changes
```

The workflow bumps `manifest.json`, opens a PR to main with auto-merge, tags the merged commit, and publishes a GitHub Release with auto-generated notes categorized by PR labels.

## CI & Merge Workflow

The `main` branch is protected by a GitHub ruleset. All four CI checks must pass before a PR can merge:

- **Pre-commit** — ruff, mypy, bandit, codespell, prettier
- **HACS** — HACS store validation
- **Hassfest** — Home Assistant integration validation (manifest, translations, config flow)
- **Run tests** — pytest with 100% coverage requirement

These run on every PR and push to `main` (defined in `.github/workflows/tests.yaml`). Always run `pre-commit run --all-files` and `pytest` locally before pushing to catch issues early.

## Code Style

- **ruff** formatter with 88-char line length
- **ruff** isort rules configured in `pyproject.toml` with `force_sort_within_sections`, known first party: `custom_components.came_domotic, tests`
- `from __future__ import annotations` in all Python files
