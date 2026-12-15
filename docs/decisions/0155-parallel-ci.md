# 0155 — Parallel CI with isolated test databases

- Status: Accepted
- Date: 2026-12-14
- Amends the CI section of [0063](0063-stage-5-release-discipline-ci-risk-defaults-rate-budget.md)

## Context

In [the baseline run](https://github.com/Zoltesh/thytrader/actions/runs/49447228051), pytest
took over nine minutes. Many database tests launched Alembic and rebuilt the same schema for
each case. A single Playwright worker spent another two and a half minutes in the browser suite
on the parallel frontend job. The aim is to finish CI within one minute, with two minutes as
the upper target for a normal run.

## Decision

Keep the two required check names and the pull request and `main` triggers. Each check inspects
all its dependencies even after a failure and passes only if every dependency succeeded.
Both matrices finish all groups on failure. New pushes still cancel obsolete runs.

- Python lint, formatting and type checks run separately from pytest. The `ci` dependency
  group supplies xdist. Local `uv run pytest` still uses normal discovery and a single process.
- `tests/ci.py` assigns each test file to one suite before import. New paths default to `core`.
  The matrix and selector names are checked together. Each runner reports its slowest tests.
- Each pytest job migrates a disposable PostgreSQL 17 database on a memory-backed volume.
  The migrations job also checks metadata drift. Workers get independent copies and set
  both test URLs before collection. The application database URL stays unset during tests.
  Workers cannot restart into an unprovisioned database.
- Tests that need a pristine schema at head can request `migrated_database`. They get a new
  database per test from a closed template migrated once per worker. Use `scratch_database`
  for cases that need an empty database or an older revision. Migration assertions still
  execute real Alembic commands.
- Web lint, type checks and the informational audit run alongside Vitest and Playwright.
  Vitest keeps its Node and browser projects. Each Playwright runner builds and serves the
  production Node app on loopback, using the local API and Chromium headless shell. Playwright
  distributes individual tests across runners, including large files. Use a fresh browser
  context and independent fixtures per test. Local runs still default to Vite and one worker.

## Tradeoffs and verification

More runners start concurrently, and each pays a setup cost. Keeping setup independent avoids
a build artifact transfer or a serial preparation job. Queue time depends on available runners.
When tuning the split, compare the full list of pytest node IDs from `--collect-only -q` with
the combined lists from `-p tests.ci --ci-suite NAME --collect-only -q`, including duplicates.
Check the slowest job in Actions and the time to both required checks, including setup.
