# Phase 3 rework: MotherDuck instead of BigQuery, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Phase 3 daily pipeline (already built on branch `phase-3-automate`) loads raw data and builds the dbt marts in **MotherDuck** instead of BigQuery, so production needs no Google Cloud account and no payment card.

**Architecture:**
- **One connection helper.** `cloud.connect()` opens the cloud database. Its location comes from `cloud.database_path()`:
  - `IDX_CLOUD_PATH` if set (tests point it at a local DuckDB file);
  - otherwise `md:<MOTHERDUCK_DATABASE or "idx_signal">`.
  For `md:` paths the token comes from env `MOTHERDUCK_TOKEN` and is passed in the connection config, never in the path string. Missing token → `RuntimeError` naming `docs/setup/motherduck.md`. The helper creates the database if it does not exist (`CREATE DATABASE IF NOT EXISTS`, then `USE`).
- **Cloud raw layer = real tables** `raw.universe`, `raw.prices`, `raw.actions` in that database, with the same columns the local raw views expose, plus `load_date DATE`. `prices` and `actions` always have `load_kind` (NULL in files → `'full'`).
- **Idempotent day load:** in one transaction, `DELETE FROM raw.<source> WHERE load_date = ?`, then `INSERT INTO raw.<source> BY NAME SELECT ... FROM read_parquet([files], union_by_name = true)`. If the table is missing it is created from the same SELECT. Columns present in the files but missing from the table are added with `ALTER TABLE ... ADD COLUMN` first. DuckDB reads the local files and MotherDuck stores the rows.
- **dbt `prod` target** = dbt-duckdb with `path: "{{ env_var('IDX_CLOUD_PATH') }}"`. `transform.run_dbt(..., "prod")` sets `IDX_CLOUD_PATH` from `cloud.database_path()` and copies the token to the env var name the MotherDuck extension reads (`motherduck_token`), mirroring how dev sets `IDX_WAREHOUSE_PATH`.
- **Everything else is unchanged:** the daily fetch, stitching, the models, Dagster job shape, CLI commands, schedule and failure summary.

**Tech stack:** removes `google-cloud-bigquery` and `dbt-bigquery`; no new packages (DuckDB's `motherduck` extension auto-loads for `md:` paths). DuckDB client 2.0.1 is inside MotherDuck's supported range (min 1.4.1, max 2.0.1 across regions, checked 2026-12-07 at https://motherduck.com/docs/duckdb-versions.json).

**Spec:** `docs/superpowers/specs/2026-12-06-idx-data-platform-design.md`, Phase 3 plus "Amendment 2026-12-07". Supersedes the BigQuery parts of `docs/superpowers/plans/2026-12-06-phase-3-automate.md` (Tasks 2, 4, 6, 7, 8, 9); its other tasks stand.

## Global Constraints

- Production must stay free with no card: MotherDuck Lite only; nothing in code or docs may ask for a card or a paid plan.
- The token is never printed, logged, put in a URL/path string, committed, or written to a file by code. Docs tell the owner to store it with `gh secret set MOTHERDUCK_TOKEN` (interactive prompt) and in the macOS Keychain for laptop use.
- Database name default `idx_signal`; env overrides `MOTHERDUCK_DATABASE` (name) and `IDX_CLOUD_PATH` (full path, tests).
- Cloud tables live in schemas `raw`, `staging`, `marts` of that database, same names as dev.
- dbt-core stays `>=1.11,<1.12`. Models stay portable (no edits expected to models).
- Re-running any day, or the whole bootstrap, must replace and never duplicate rows.
- Tests never touch the network; every cloud test uses a local DuckDB file via `IDX_CLOUD_PATH`.
- No `padi-data-prod`, no Google Cloud anything remains in code, workflows or setup docs (history docs may mention it as the old choice).

## Review Focus

1. Re-running `load_day` for the same date leaves row counts unchanged (delete + insert in one transaction; a failure mid-insert must not leave the day deleted).
2. A day folder whose files have a column the cloud table lacks (old Phase 1 files without `load_kind` vs new files with it, in either order).
3. First-ever run: no database, no raw tables, no marts → `recently_active_tickers` empty, `tickers_with_full_load` empty, `latest_ihsg_date` None, nothing crashes.
4. `MOTHERDUCK_TOKEN` missing or wrong → one clean line from `idx cloud-bootstrap` / `idx daily --target prod`, never a traceback containing the token.
5. A schema named `raw` in another attached database (MotherDuck accounts have `sample_data`, `my_db`) must not confuse existence checks: filter on `table_catalog = current_database()`.

---

### Task 1: MotherDuck cloud module

**Files:**
- Rewrite: `src/idx_signal/cloud.py`
- Modify: `src/idx_signal/warehouse.py` (`_view_exists` filters `table_catalog = current_database()`)
- Modify: `pyproject.toml`, `uv.lock` (remove `dbt-bigquery`, `google-cloud-bigquery`; `uv lock` then `uv sync`)
- Rewrite: `tests/test_cloud.py`

**Interfaces (produces):**
- `database_path() -> str`
- `connect() -> duckdb.DuckDBPyConnection` (raises `RuntimeError` mentioning `MOTHERDUCK_TOKEN` and `docs/setup/motherduck.md` when an `md:` path has no token)
- `load_partition(con, source: str, load_date: date) -> int`, `load_day(con, load_date) -> dict[str, int]`, `bootstrap(con) -> dict[str, int]` (same meaning as today: rows loaded per source)
- `recently_active_tickers(con) -> set[str]` (same SQL meaning as the BigQuery version; empty if marts missing)
- `tickers_with_full_load(con)` and `latest_ihsg_date(con)`: reuse `warehouse.tickers_with_full_load` / `warehouse.latest_ihsg_date` (they work on tables too); re-export or call them, don't duplicate SQL.
- Remove: `client`, `ensure_dataset`, `prepare`, `date_schema`, all `google` imports.

- [ ] **Step 1: Tests** (all with `IDX_DATA_DIR=tmp` raw files written by `storage.write_raw` and `IDX_CLOUD_PATH=tmp/cloud.duckdb`):
  - `test_database_path_default_and_overrides`: no env → `md:idx_signal`; `MOTHERDUCK_DATABASE=x` → `md:x`; `IDX_CLOUD_PATH` wins.
  - `test_connect_md_without_token_raises` (no network: must raise before connecting).
  - `test_load_partition_creates_table_with_load_date_and_load_kind`: `raw.prices` rows carry `load_date` (DATE) and `load_kind='full'` when files lack it.
  - `test_load_day_rerun_replaces_not_duplicates`: load, rewrite the day's files with fewer rows, load again → count equals new files; other days untouched.
  - `test_failed_insert_keeps_previous_day` (e.g. monkeypatch to raise after delete → old rows still there).
  - `test_new_column_added_on_later_load`: first day without `load_kind`, second day with an extra column → both days queryable.
  - `test_universe_has_no_load_kind_and_dates_are_dates` (`listing_date`, `delisted_on`, `load_date` are DATE even when `delisted_on` is all null).
  - `test_bootstrap_loads_every_partition` and re-run gives same totals and same table counts.
  - `test_first_run_helpers_empty`: on an empty database `recently_active_tickers` = set(), `tickers_with_full_load` = set(), `latest_ihsg_date` is None.
  - `test_recently_active_tickers` on hand-made `marts.dim_date` / `marts.fct_daily_price` tables (excludes IHSG and non-trading rows, last 5 dates only).
  - `test_exists_check_ignores_other_catalog`: ATTACH a second database with a `raw.prices` table; on the main one `tickers_with_full_load` is still empty.
- [ ] **Step 2:** Run, see failures. **Step 3:** Implement. **Step 4:** `uv run pytest -q && uv run ruff check .` all green (other test files that import the removed BigQuery API will be fixed in Task 2; if they fail only for that reason, note it and leave them for Task 2).
- [ ] **Step 5: Commit** `feat: MotherDuck cloud loader replaces BigQuery`.

### Task 2: prod target, pipeline and CLI on MotherDuck

**Files:**
- Modify: `transform/profiles.yml` (prod = `type: duckdb`, `path: "{{ env_var('IDX_CLOUD_PATH') }}"`, threads 4; header comment rewritten)
- Modify: `src/idx_signal/transform.py` (prod sets `IDX_CLOUD_PATH` from `cloud.database_path()`; for `md:` paths requires `MOTHERDUCK_TOKEN` and copies it to `os.environ["motherduck_token"]`; error text points to `docs/setup/motherduck.md`)
- Modify: `src/idx_signal/pipeline.py` (rename op `load_to_bigquery_op` → `load_to_cloud_op`; prod uses `cloud.connect()`, closes the connection before dbt runs; docstrings say MotherDuck)
- Modify: `src/idx_signal/cli.py` (`cloud-bootstrap` uses `cloud.connect()`; `RuntimeError` and `duckdb.Error` from connecting print one line without traceback; help texts say MotherDuck; remove google import)
- Modify: `tests/test_transform.py`, `tests/test_pipeline.py`, `tests/test_cli.py`

- [ ] **Step 1: Tests:**
  - `test_prod_target_builds_on_cloud_file` (end to end, no network): fixture raw data → `uv run idx cloud-bootstrap` via CliRunner with `IDX_CLOUD_PATH=tmp/cloud.duckdb` → exit 0, and `marts.fct_daily_price` in that file has the same row count as the dev build of the same fixture.
  - `test_cloud_bootstrap_twice_same_counts`.
  - `test_run_dbt_prod_requires_token_for_md` (no `IDX_CLOUD_PATH`, no token → `RuntimeError`, dbt never invoked).
  - `test_cloud_bootstrap_missing_token_is_a_clean_error` (exit 1, one line mentioning `MOTHERDUCK_TOKEN`, no traceback).
  - Pipeline tests updated for `load_to_cloud_op`; prod order still load → transform.
  - Keep `test_prod_target_parses_offline` meaning (dbt `parse --target prod` with `IDX_CLOUD_PATH` set to a tmp file).
- [ ] **Step 2–4:** fail, implement, `uv run pytest -q && uv run ruff check .` green.
- [ ] **Step 5: Commit** `feat: dbt prod target, daily job and bootstrap on MotherDuck`.

### Task 3: workflow and docs

**Files:**
- Modify: `.github/workflows/daily.yml` (drop `google-github-actions/auth`; env `MOTHERDUCK_TOKEN: ${{ secrets.MOTHERDUCK_TOKEN }}`; header lists the one secret; comments say MotherDuck)
- Modify: `tests/test_workflows.py` (no `google-github-actions`; token only via `secrets.MOTHERDUCK_TOKEN`; still `permissions: contents: read`, concurrency, timeout, failure summary)
- Delete: `docs/setup/google-cloud.md`; Create: `docs/setup/motherduck.md`
- Modify: `README.md`, `docs/study/phase-3.md`, `.gitignore` comment if it mentions GCP (keep the key-file patterns, harmless)

`docs/setup/motherduck.md` (owner guide, same tone as the old one; placeholders in `<ANGLE_BRACKETS>`):
1. Sign up at https://motherduck.com (free; Lite plan; **do not add a card**: without one MotherDuck cannot bill, it throttles).
2. Create an access token: Settings → Access Tokens → Create token, type Read/Write, name `idx-signal-github`. Copy it once.
3. GitHub: `gh secret set MOTHERDUCK_TOKEN` (paste at the hidden prompt). Never in chat, a file or a commit.
4. Laptop: `security add-generic-password -a "$USER" -s idx-signal-motherduck -w` (paste at the hidden prompt). Then commands run as `MOTHERDUCK_TOKEN=$(security find-generic-password -s idx-signal-motherduck -w) uv run idx cloud-bootstrap`; the value is never shown.
5. Security note: token = full access to the MotherDuck account; revoke in Settings → Access Tokens if leaked, then replace both copies.
6. Checklist: account on Lite with no card; `gh secret list` shows `MOTHERDUCK_TOKEN`; Keychain item exists (`security find-generic-password -s idx-signal-motherduck >/dev/null && echo ok`); Actions email notifications on.
- Study guide `phase-3.md`: replace BigQuery sections with MotherDuck (what it is, why it was chosen over BigQuery: card hold and sandbox 60-day expiry, the delete+insert idempotency vs partition truncate, dual local/cloud execution). Keep "Try it" outputs as placeholders to fill after bring-up.

- [ ] **Steps:** tests first for the workflow, then docs, `uv run pytest -q && uv run ruff check .`, commit `ci, docs: MotherDuck workflow and setup guide`.

### Task 4: bring-up with the owner (controller, not dispatched)

1. Owner completes `docs/setup/motherduck.md` and says so.
2. Controller runs `MOTHERDUCK_TOKEN=$(security find-generic-password -s idx-signal-motherduck -w) uv run idx cloud-bootstrap` and checks MotherDuck marts against local: `fct_daily_price` 1,011,496 rows, `dim_date` 1,203, `dim_company` 975, dbt 0 errors.
3. With the owner's explicit OK: push `phase-3-automate`, `gh workflow run daily.yml --ref phase-3-automate`, `gh run watch`.
4. Paste real query outputs into `docs/study/phase-3.md`, commit `docs: phase 3 real cloud outputs`.
