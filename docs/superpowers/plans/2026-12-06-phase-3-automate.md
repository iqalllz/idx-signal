# Phase 3: Automate in the Cloud, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On every weekday evening, a GitHub Actions run:
1. fetches the latest IDX prices;
2. re-downloads the full history of any stock with a new split or dividend;
3. loads the raw data into BigQuery;
4. rebuilds the dbt marts there.

A failed run emails the owner. Every push gets CI: ruff, plus pytest, which already includes `dbt build` on the made-up fixture with DuckDB. Local development keeps working on DuckDB exactly as now.

**Architecture:**
- **Raw data lives in BigQuery.** It goes into dataset `raw`, with tables `universe`, `prices` and `actions`, each partitioned by `load_date`. There is no Cloud Storage. The pipeline writes Parquet on the runner with the existing `storage.write_raw`. A new `cloud.py` then loads each day's files into the matching BigQuery partition with `WRITE_TRUNCATE`, so re-running a day replaces it.
- **One dbt project with two targets:**
  - `dev`: DuckDB, as now;
  - `prod`: BigQuery, `method: oauth`, using Application Default Credentials.
- **Dagster defines the daily job.** It is a thin layer over the existing functions. The CLI command `idx daily` and the GitHub workflow both run that one job.
- **Incremental, stateless daily fetch:**
  - Every run downloads the last 10 calendar days for all tickers. These rows are marked `load_kind = 'daily'`.
  - Any ticker with a split or dividend inside that window gets its **full history** re-downloaded, marked `load_kind = 'full'`.
  - Staging builds each ticker's series from its latest full load, plus newer daily rows dated after the end of that load. This retires the Phase 2 "one full download per ticker" caveat.

**Tech stack:**
- New: `google-cloud-bigquery`, `dbt-bigquery`, `dagster`, `dagster-dbt`, all at versions uv resolves alongside dbt-core `>=1.11,<1.12`.
- GitHub Actions with `actions/checkout`, `astral-sh/setup-uv` and `google-github-actions/auth`.
- Everything from Phases 1 and 2.

**Spec:** `docs/superpowers/specs/2026-12-06-idx-data-platform-design.md`. This plan covers that spec's **Phase 3 (Automate in the cloud)**, with the owner's choice of Google Cloud (option A, 2026-12-06).

## Owner-only steps (the plan prepares them; the owner does them)

Some steps need the owner's own Google Cloud account, card and GitHub secrets. The executor never handles passwords, card details or key contents.

1. **Install the gcloud CLI.** The executor may run `brew install --cask google-cloud-sdk`, but only after the owner says yes in chat. The owner then runs `gcloud auth login` and `gcloud auth application-default login`.
2. **Set up the project.** Create a Google Cloud project, link a billing account, and add a **USD 1 budget alert**.
3. **Create the service account.** It is called `idx-pipeline`, with roles `roles/bigquery.dataEditor` and `roles/bigquery.jobUser` on the project only. The owner creates a JSON key for it.
4. **Store the secrets in GitHub.**
   - The owner runs `gh secret set GCP_SA_KEY < key.json` and then deletes `key.json`.
   - The owner also runs `gh variable set GCP_PROJECT_ID` and `gh variable set BQ_LOCATION`, with the value `asia-southeast2` (Jakarta).

Task 8 writes these up as `docs/setup/google-cloud.md`, with every command. **Task 9 stops** until the owner confirms steps 1–4 are done.

## Global constraints

- **Secrets never enter the repo, logs or chat.**
  - `.gitignore` gains `*.json` key patterns: `*-key.json`, `gcp-*.json` and `key.json`.
  - No code prints credential contents.
  - The workflow uses `google-github-actions/auth` with the `credentials_json: ${{ secrets.GCP_SA_KEY }}` input.
- **Least privilege:**
  - The service account has only the two BigQuery roles.
  - The workflow sets `permissions: contents: read`.
- **Cost:**
  - Usage must stay inside the BigQuery free tier: about 1M rows, far below the free storage and query allowance. The owner confirms the current free-tier figures on Google's pricing page during setup.
  - GitHub Actions minutes must stay under 300 a month. That means a daily run of about 10 minutes or less, and CI of about 3 minutes or less.
- **Portability:** dbt models stay engine-neutral, following the Phase 2 rules: `dbt.type_*` macros, no `::`, no QUALIFY, no DuckDB-only functions. Anything engine-specific goes in Python, never in models.
- **Local behaviour does not change:**
  - Every Phase 1 and 2 command keeps working on DuckDB with no cloud credentials.
  - Tests never touch the network or Google Cloud. They mock the BigQuery client and yfinance.
- **Polite fetching, as in Phase 1:**
  - batches of 50 symbols with 2 s pauses;
  - 3 retries with backoff;
  - an honest User-Agent for HTTP;
  - never work around bot protection.
- **The schedule** is cron `0 11 * * 1-5`: 11:00 UTC, which is 18:00 WIB on weekdays. The workflow also has `workflow_dispatch` for manual runs and a concurrency group, so two runs never overlap.
- **Readable code:** everything is written to be studied, with "why" docstrings.

## Review focus

These are failure modes the spec implies but no ordinary test exercises, most likely first. Each one has a test in the task that owns it.

1. **Yahoo rate-limiting or blocking GitHub's datacenter IP.**
   - The daily fetch must not fail silently with zero rows.
   - If 50% or more of the tickers that returned data in the previous full load come back empty, the run fails with a clear message, and GitHub emails the owner. *(Task 3)*
2. **A holiday or weekend manual run with no new rows.**
   - The run must succeed, rebuild nothing new, and say "no new trading data" in the job summary.
   - The 50% rule above must **not** trigger when the empty result is due to a holiday, which is when IHSG itself has no new row. *(Task 3)*
3. **The same day run twice** (a manual re-run).
   - BigQuery partition `load_date=<day>` is replaced, not appended to.
   - The marts must not double. *(Task 4)*
4. **A stock with a split inside the 10-day window, on consecutive daily runs.**
   - The first run loads a full history.
   - The next runs, still seeing the split in the window, load another full history each time.
   - Staging must always pick the newest full load, and must never stitch daily rows that pre-date that full load's last date. *(Tasks 1 and 3)*
5. **Phase 1 raw files with no `load_kind` column.** They must be treated as `'full'` both locally (DuckDB `union_by_name` gives NULL) and in BigQuery (the bootstrap fills the column in). *(Tasks 1 and 9)*

---

## File structure

```
idx-signal/
  src/idx_signal/
    prices.py            # + update_prices(...) incremental fetch; load_kind column
    cloud.py             # BigQuery loading: ensure_dataset, load_partition, bootstrap
    pipeline.py          # Dagster ops/job "daily" composing the steps
    transform.py         # run_dbt gains target; prod env checks
    cli.py               # + idx daily, idx cloud-bootstrap; transform --target
  transform/
    profiles.yml         # + prod (bigquery, oauth)
    models/staging/stg_prices.sql, stg_actions.sql   # full + daily stitching
  .github/workflows/
    ci.yml
    daily.yml
  docs/setup/google-cloud.md
  docs/study/phase-3.md
  tests/test_update_prices.py, test_cloud.py, test_pipeline.py, test_workflows.py
```

---

### Task 1: `load_kind` and stitching full and daily loads in staging

**Files:**
- Modify:
  - `src/idx_signal/prices.py`: `_write_batch` and `backfill_prices` add the column `load_kind = "full"` to the prices and actions frames.
  - `transform/models/staging/stg_prices.sql`, `stg_actions.sql` and `_staging.yml`.
  - `tests/dbt_fixtures.py`, `tests/test_transform.py` and `tests/test_prices.py`.

**Interfaces:**
- **Produces:**
  - **Raw columns:** raw prices and actions gain `load_kind` (`'full'` or `'daily'`). A missing value is treated as `'full'`.
  - **`stg_prices` semantics** for each ticker:
    1. `base_load` is the maximum `load_date` among its rows where `coalesce(load_kind, 'full') = 'full'`.
    2. `base_end` is the maximum `date` among that load's rows.
    3. The result keeps all rows of `base_load`, **plus** rows from loads after `base_load` with `date > base_end`.
    4. Duplicates among those are removed with the existing `ROW_NUMBER` rule (newest `load_date`, then newest `_loaded_at`).
    5. A ticker with **no** full load keeps all its daily rows, deduplicated the same way, and is flagged by a warn test.
  - **`stg_actions`:** the same rule, keyed the same way.
  - The header comment and YAML text are rewritten. The Phase 2 "ASSUMPTION" paragraph is replaced by the new rule and why it makes the adjustment basis consistent:
    - all rows up to `base_end` come from one download;
    - later daily rows have no new action since then (the daily fetch triggers a full reload whenever an action falls inside its window), so Yahoo's basis is unchanged.

**Fixture additions** (appended; earlier assertions stay valid):
- **GGGG, full load** under `load_date=2026-12-06`, for 2026-01-05..2026-01-08, closes 50, 51, 52, 53.
- **GGGG, daily load** under `load_date=2026-12-08` with `load_kind='daily'`:
  - 2026-01-08 with close **99**, which must lose because it is not after `base_end`;
  - 2026-01-12 with close 54, which must be kept.
- **HHHH, two loads:**
  - a full load under `load_date=2026-12-06`: 2026-01-05..2026-01-08, closes 10, 10, 10, 10;
  - a newer full load under `load_date=2026-12-09`: 2026-01-05..2026-01-12, closes 5, 5, 5, 5, 5. This represents a split re-adjustment.
  - The result must use only the 2026-12-09 rows, close 5 throughout.
- **IIII, a daily load only** under `load_date=2026-12-08`: 2026-01-12, close 7.
- All of these tickers are added to the newest universe partition.

- [ ] **Step 1: Write the failing tests.**
  - `test_write_batch_marks_full`, in `test_prices.py`: the written prices and actions frames have `load_kind == "full"`.
  - `test_stitch_full_plus_later_daily`:
    - GGGG dates are 01-05..01-08 and 01-12;
    - the close on 01-08 is 53, not 99;
    - the close on 01-12 is 54.
  - `test_newest_full_load_wins_whole_series`: HHHH has 5 rows, all with close 5. Review focus 4.
  - `test_missing_load_kind_treated_as_full`: the Phase 2 fixture rows, written without the column, still appear unchanged. Review focus 5.
  - `test_daily_only_ticker_kept`: IIII has 1 row.
- [ ] **Step 2: Run `uv run pytest tests/test_transform.py tests/test_prices.py -v`.** Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - Add the warn-severity singular test `transform/tests/warn_ticker_without_full_load.sql`.
  - Any rule the tests leave open, write as plain CTEs: `loads`, `base`, `kept` and `ranked`.
- [ ] **Step 4: Run the full suite with `uv run ruff format --check && uv run ruff check && uv run pytest -q`.** Expected: everything passes.
- [ ] **Step 5: Commit** with the message `feat: load_kind and full-plus-daily stitching in staging`.

### Task 2: dbt `prod` target and a target-aware runner

**Files:**
- Modify:
  - `pyproject.toml`: add `dbt-bigquery` and `google-cloud-bigquery`;
  - `transform/profiles.yml`;
  - `transform/models/staging/_sources.yml`: no change expected. Schema `raw` is the DuckDB schema and also the BigQuery dataset `raw` in the same project; confirm with the parse test.
  - `src/idx_signal/transform.py`;
  - `src/idx_signal/cli.py`: `transform --target`;
  - `tests/test_transform.py` and `tests/test_cli.py`.

**Interfaces:**
- **Produces:**
  - **`profiles.yml` target `prod`:**
    - `type: bigquery`, `method: oauth`;
    - `project: "{{ env_var('GCP_PROJECT_ID') }}"`;
    - `dataset: idx` (the default; the custom schemas make `staging` and `marts`);
    - `location: "{{ env_var('BQ_LOCATION', 'asia-southeast2') }}"`;
    - `threads: 4`, `job_execution_timeout_seconds: 600`.
  - **`transform.run_dbt(args: list[str], target: str = "dev") -> bool`**
    - Appends `--target <target>`.
    - For `dev` it sets `IDX_WAREHOUSE_PATH` as now.
    - For `prod` it requires `GCP_PROJECT_ID` in the environment; if it is missing, it raises `RuntimeError("set GCP_PROJECT_ID (see docs/setup/google-cloud.md)")`.
  - **`idx transform [--select] [--target dev|prod]`**
    - `dev` does the DuckDB view refresh as now.
    - `prod` skips DuckDB entirely.
- **Facts the executor should know:**
  - With `method: oauth`, dbt-bigquery uses Application Default Credentials: on a laptop from `gcloud auth application-default login`, and in CI from the auth action. No key path goes into the profile.
  - Using `dbt parse` keeps the offline test from opening a connection.

- [ ] **Step 1: Write the failing tests.**
  - `test_prod_target_parses_offline`:
    - with `GCP_PROJECT_ID=dummy-project`, `run_dbt(["parse"], target="prod")` returns True;
    - it makes no network call, because `parse` doesn't connect.
  - `test_run_dbt_prod_requires_project`: with `GCP_PROJECT_ID` unset, it raises RuntimeError mentioning the setup doc.
  - `test_transform_cli_target_prod_skips_duckdb`:
    - with `run_dbt` and `ensure_packages` monkeypatched and `warehouse.connect` patched to fail, `--target prod` still exits 0;
    - `run_dbt` receives `target="prod"`.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement,** then run `uv add dbt-bigquery google-cloud-bigquery`.
  - The dbt-bigquery version must satisfy the dbt-core `>=1.11,<1.12` pin.
  - If the SSL-verification problem from Phase 2 blocks a dependency, report BLOCKED with the package name. Never disable certificate checks.
- [ ] **Step 4: Run the full suite.** Expected: everything passes.
- [ ] **Step 5: Commit** with the message `feat: dbt BigQuery prod target and target-aware runner`.

### Task 3: Incremental daily fetch

**Files:**
- Modify:
  - `src/idx_signal/prices.py`;
  - `tests/test_update_prices.py` (new).

**Interfaces:**
- **Consumes:**
  - `reshape_download`, `_download_with_retry` and `to_yf_symbol`, plus the constants;
  - `storage.write_raw`.
- **Produces:**
  - `DAILY_WINDOW_DAYS = 10`.
  - `class FetchLooksBlocked(RuntimeError)`.
  - **`update_prices(tickers: list[str], today: date, load_date: date, *, expected_active: set[str] | None = None, download=yf.download, sleep=time.sleep) -> UpdateResult`**
    1. **Fetch the window** for all tickers plus IHSG: `[today - DAILY_WINDOW_DAYS, today]`, batched as in the backfill.
    2. **Choose the full reloads.** `full_tickers` is every ticker whose window actions frame has a row with `dividend != 0` or `split_ratio != 0`. Each gets its full history re-downloaded from `config.BACKFILL_START`, through the same batch and retry path, and written with `load_kind='full'`.
    3. **Write the daily rows.** All other tickers' window rows are written with `load_kind='daily'`.
    4. **File layout:** files live under `prices/load_date=<load_date>/<TICKER>.parquet` and `actions/...`. A ticker gets **one** file per load date: its full history if it is in `full_tickers`, otherwise its window rows.
    5. **Detect a holiday or weekend.** If IHSG returned no row for `today`, then `today` is not a trading day, because the workflow runs after the close and a trading day always has today's IHSG row. In that case the function writes nothing, skips the blocking check, and returns `UpdateResult(no_new_data=True, ...)`.
    6. **Detect blocking.** If `expected_active` is given and today is a trading day (IHSG has a row for `today`), and 50% or more of `expected_active` returned no row for `today`, it raises `FetchLooksBlocked` with the counts.
  - **`@dataclass UpdateResult`** with fields:
    - `no_new_data: bool`;
    - `daily_tickers: list[str]`;
    - `full_tickers: list[str]`;
    - `empty_tickers: list[str]`;
    - `rows_written: int`.

- [ ] **Step 1: Write the failing tests,** with a fake `download` returning hand-built yfinance-shaped frames, like Phase 1's `make_yf_frame`.
  - `test_window_rows_written_as_daily`: AAAA and BBBB with no actions get one file each, with `load_kind` 'daily' and window rows only.
  - `test_action_in_window_triggers_full_reload`:
    - BBBB has a split inside the window;
    - the second `download` call covers `BACKFILL_START`..`today` for `["BBBB.JK"]` only;
    - BBBB's file has `load_kind` 'full' and contains the full-history rows.
  - `test_holiday_returns_no_new_data_without_block_check`: IHSG has no row for `today` and every ticker is empty, so the result is `no_new_data`. No exception is raised. Review focus 2.
  - `test_blocked_fetch_raises`: IHSG has today's row, but 30 of 40 `expected_active` tickers have none, so `FetchLooksBlocked` is raised. Review focus 1.
  - `test_same_load_date_rerun_overwrites_files`: calling it twice with the same `load_date` leaves one file per ticker.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement.** Reuse the batch and retry helpers; don't copy them.
- [ ] **Step 4: Run the full suite.** Expected: everything passes.
- [ ] **Step 5: Commit** with the message `feat: incremental daily price fetch with full reload on new actions`.

### Task 4: BigQuery loader

**Files:**
- Create: `src/idx_signal/cloud.py` and `tests/test_cloud.py`.

**Interfaces:**
- **Produces:**
  - `RAW_DATASET = "raw"`, `RAW_SOURCES = ("universe", "prices", "actions")`.
  - **`client(project: str | None = None) -> bigquery.Client`**
    - Takes its project from `GCP_PROJECT_ID`.
    - Uses Application Default Credentials.
    - Raises `RuntimeError` naming `docs/setup/google-cloud.md` when the project is unset.
  - **`ensure_dataset(bq, location: str) -> None`**
    - Creates `raw` if it is missing (`exists_ok`), in `BQ_LOCATION` (default `asia-southeast2`).
  - **`load_partition(bq, source: str, load_date: date) -> int`**
    1. Reads every Parquet file under `raw_dir()/<source>/load_date=<d>/`.
    2. Concatenates them and adds the column `load_date` (DATE). The hive partition value isn't inside the files.
    3. Fills `load_kind` with `'full'` where it is missing, for prices and actions only.
    4. Loads into `<project>.raw.<source>$YYYYMMDD` with `LoadJobConfig`: `write_disposition=WRITE_TRUNCATE`, `time_partitioning=TimePartitioning(field="load_date", type_=DAY)`, and `schema_update_options=[ALLOW_FIELD_ADDITION]`. It uses `load_table_from_dataframe`, which needs pyarrow and is already installed.
    5. Waits for the job and returns the row count.
    6. If there are no files, it returns 0 and doesn't call BigQuery.
  - **`load_day(bq, load_date: date) -> dict[str, int]`**
    - Runs `load_partition` for each source and returns the counts.
  - **`bootstrap(bq) -> dict[str, int]`**
    - Loads **every** existing local partition for every source. Used once, in Task 9.
    - Returns the total rows per source.
  - **`recently_active_tickers(bq) -> set[str]`**
    - Returns stock tickers (not IHSG) that have `has_trade = true` on any of the 5 most recent dates in `marts.dim_date`, read from `marts.fct_daily_price`.
    - These become `expected_active` for `update_prices`.
    - Returns an empty set if the marts don't exist yet, which disables the blocking check on the very first run.
    - It runs in BigQuery only, so it may use BigQuery SQL.

- [ ] **Step 1: Write the failing tests,** using a fake BigQuery client object that records calls. Never import credentials.
  - `test_load_partition_truncates_one_partition`: the destination ends with `raw.prices$20261206`, and the config is `WRITE_TRUNCATE` plus DAY partitioning on `load_date`. Review focus 3.
  - `test_load_partition_adds_load_date_and_default_load_kind`: a frame without `load_kind` is sent with `load_kind == 'full'` and `load_date == date(2026,12,6)`.
  - `test_load_partition_no_files_no_call`.
  - `test_bootstrap_loads_every_partition`: two local partitions give two load calls per source that has files.
  - `test_client_requires_project`.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: everything passes.
- [ ] **Step 5: Commit** with the message `feat: BigQuery raw loader with idempotent daily partitions`.

### Task 5: Dagster daily job and `idx daily`

**Files:**
- Create: `src/idx_signal/pipeline.py` and `tests/test_pipeline.py`.
- Modify: `pyproject.toml` (add `dagster`), `src/idx_signal/cli.py` and `tests/test_cli.py`.

**Interfaces:**
- **Produces:**
  - **`pipeline.daily_job`**: a Dagster `@job` of ops, in this order:
    1. `refresh_universe_op`: `universe.refresh_universe(load_date)`.
    2. `update_prices_op`: `prices.update_prices`, with `expected_active` from `cloud.recently_active_tickers` when the target is `prod`, else `None`.
    3. `load_to_bigquery_op`: `cloud.load_day`. On `dev` it does nothing.
    4. `transform_op`: `transform.ensure_packages()`, then `transform.run_dbt(["build"], target)`. On `dev`, first refresh the DuckDB raw views.
    5. `summary_op`: writes a Markdown summary to the path in env `GITHUB_STEP_SUMMARY` when it is set, else prints it. The summary covers rows written, full reloads, `no_new_data`, and the dbt result.
  - **Run config:** `{"ops": {...: {"config": {"target": "dev"|"prod", "load_date": "YYYY-MM-DD"}}}}`. Build it with one helper, `pipeline.run_config(target, load_date)`, so the CLI and tests don't repeat it.
  - **`no_new_data`:** when true, ops 3–4 are skipped, by returning early inside them. The summary says "no new trading data", and the run succeeds.
  - **`idx daily [--target dev|prod] [--load-date]`**
    - Runs `pipeline.daily_job.execute_in_process(run_config=...)`.
    - Exits 0 on success. On failure it exits 1, printing the failing op's error message in one line, never a full Dagster dump.
  - **Dagster UI for the demo:** document `uv run dagster dev -m idx_signal.pipeline`. This needs a `defs = Definitions(jobs=[daily_job])` in `pipeline.py`.
  - Ruling: Dagster is used as a job graph and a local UI only. The schedule lives in GitHub Actions cron, which needs no always-on Dagster daemon, following the spec's Phase 3 text.

- [ ] **Step 1: Write the failing tests,** with all step functions monkeypatched inside `pipeline`.
  - `test_daily_job_runs_steps_in_order_dev`:
    - the recorded call order is universe, prices, then transform;
    - no BigQuery call is made on `dev`.
  - `test_daily_job_prod_loads_then_transforms`: the order is universe, prices, load_day, then transform with `target='prod'`.
  - `test_no_new_data_skips_load_and_transform`: the run succeeds and the summary contains "no new trading data". Review focus 2.
  - `test_summary_written_to_github_step_summary`: with `GITHUB_STEP_SUMMARY` pointing at a tmp file, the file contains "Rows written".
  - `test_cli_daily_failure_exit_code`: when the prices op raises `FetchLooksBlocked("…")`, the exit code is 1 and the message contains "FetchLooksBlocked".
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: everything passes.
- [ ] **Step 5: Commit** with the message `feat: dagster daily job and idx daily command`.

### Task 6: GitHub Actions workflows

**Files:**
- Create: `.github/workflows/ci.yml`, `.github/workflows/daily.yml` and `tests/test_workflows.py`.
- Modify: `.gitignore` (the key-file patterns from Global constraints).

**Interfaces:**
- **Produces `ci.yml`:**
  - Runs `on: [push, pull_request]` with `permissions: contents: read`.
  - Job `test` on `ubuntu-latest`, with steps:
    1. checkout;
    2. `astral-sh/setup-uv` with caching enabled;
    3. `uv sync`;
    4. `uv run ruff format --check`;
    5. `uv run ruff check`;
    6. `uv run pytest -q`.
  - `timeout-minutes: 15`.
- **Produces `daily.yml`:**
  - Runs on `schedule: - cron: "0 11 * * 1-5"` and `workflow_dispatch`.
  - `concurrency: {group: daily, cancel-in-progress: false}`, `permissions: contents: read`, `timeout-minutes: 45`.
  - Steps:
    1. checkout;
    2. setup-uv;
    3. `uv sync`;
    4. `google-github-actions/auth` with `credentials_json: ${{ secrets.GCP_SA_KEY }}`;
    5. `uv run idx daily --target prod`, with env `GCP_PROJECT_ID: ${{ vars.GCP_PROJECT_ID }}` and `BQ_LOCATION: ${{ vars.BQ_LOCATION }}`.
  - Pin each action to its current major version tag, read from the action's README when writing the file. Add a comment saying that pinning to a commit SHA is the stricter option.
- **Failure alerts:** GitHub emails the owner when a scheduled workflow fails, because notifications go to the user who last changed the cron file. Document this in the workflow header comment, along with how to check notification settings.

- [ ] **Step 1: Write the failing tests** in `test_workflows.py`, using `yaml.safe_load` and adding `pyyaml` as a dev dependency if it is missing.
  - `test_ci_runs_lint_and_tests`.
  - `test_daily_schedule_and_dispatch`: the cron is exactly `"0 11 * * 1-5"`, and `workflow_dispatch` is present.
  - `test_daily_least_privilege_and_concurrency`: `permissions == {"contents": "read"}` and the concurrency group is `daily`.
  - `test_daily_uses_secret_not_inline_key`: the auth step's `credentials_json` is exactly `${{ secrets.GCP_SA_KEY }}`, and no step contains `private_key`.
  - `test_gitignore_blocks_key_files`.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Write the workflows.**
- [ ] **Step 4: Run the full suite.** Expected: everything passes.
- [ ] **Step 5: Commit** with the message `ci: test workflow and weekday daily pipeline workflow`.

### Task 7: `idx cloud-bootstrap` command

**Files:**
- Modify: `src/idx_signal/cli.py` and `tests/test_cli.py`.

**Interfaces:**
- **Produces `idx cloud-bootstrap`.** It:
  1. requires `GCP_PROJECT_ID`;
  2. runs `cloud.ensure_dataset`, then `cloud.bootstrap`, and prints the rows per source;
  3. runs `transform.ensure_packages()` and `run_dbt(["build"], "prod")`;
  4. exits 0 or 1 like `idx transform`.
- It is safe to re-run: every partition is truncated and re-loaded.

- [ ] **Step 1: Write the failing tests,** with `cloud` and `transform` monkeypatched.
  - `test_cloud_bootstrap_requires_project`.
  - `test_cloud_bootstrap_loads_then_builds_prod`.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: everything passes.
- [ ] **Step 5: Commit** with the message `feat: idx cloud-bootstrap`.

### Task 8: Setup guide, README and study guide

**Files:**
- Create: `docs/setup/google-cloud.md` and `docs/study/phase-3.md`.
- Modify: `README.md`.

- [ ] **Step 1: Write `docs/setup/google-cloud.md`.**
  - The owner-only steps 1–4, with exact commands: `gcloud projects create`, `gcloud billing projects link`, `gcloud services enable bigquery.googleapis.com`, `gcloud iam service-accounts create`, `gcloud projects add-iam-policy-binding` (both roles), `gcloud iam service-accounts keys create key.json`, `gh secret set`, `gh variable set`, then `rm key.json`.
  - Where to create the USD 1 budget alert in the console.
  - How to check the BigQuery free tier on Google's pricing page.
  - A "what each step is for" line under each command.
  - A **security note:**
    - never commit or paste the key;
    - the roles are deliberately narrow;
    - Workload Identity Federation is the keyless upgrade path.
- [ ] **Step 2: Add a Phase 3 section to `README.md`.** It covers:
  - `idx daily` locally (`--target dev`);
  - `idx transform --target prod`;
  - `idx cloud-bootstrap`;
  - the two workflows and the email-on-failure behaviour;
  - the Dagster UI command;
  - the cost guardrails.
- [ ] **Step 3: Write `docs/study/phase-3.md`,** in the Phase 1 and 2 format.
  - **What we built.**
  - **Walk the code:** `update_prices`, `cloud.py`, `pipeline.py`, the workflows, and the staging stitching.
  - **Why these choices:**
    - BigQuery raw tables versus Cloud Storage;
    - partition truncation for idempotency;
    - stateless full-reload on actions, and why the adjustment basis stays consistent;
    - the holiday and blocking checks;
    - GitHub cron versus a Dagster daemon;
    - OAuth with ADC versus key paths;
    - least privilege.
  - **Try it:**
    - run `idx daily --target dev`;
    - open the Dagster UI;
    - after Task 9, three BigQuery queries with real output: row counts per mart, the latest IHSG date, and the stocks fully reloaded in the latest run.
  - **Interview questions:** 8, each with a short answer.
- [ ] **Step 4: Run the full suite.** Expected: everything passes.
- [ ] **Step 5: Commit** with the message `docs: google cloud setup guide, README and phase 3 study guide`.

### Task 9: Cloud bring-up (needs the owner; executed with the owner)

**Prerequisite:** the owner confirms in chat that the owner-only steps 1–4 are done. Until then, stop and report BLOCKED with "waiting for owner setup".

- [ ] **Step 1: Run the bootstrap.** Run `GCP_PROJECT_ID=<owner's project> uv run idx cloud-bootstrap` on the laptop, which uses the owner's Application Default Credentials. It passes when:
  - the BigQuery `marts` tables match the local DuckDB counts: `fct_daily_price` 1,011,496, `dim_date` 1203 and `dim_company` 975;
  - dbt shows 0 errors, with the same warn tests as local.
- [ ] **Step 2: Push the branch, then trigger the workflow manually,** **after the owner approves pushing**. Run `gh workflow run daily.yml --ref <branch>`, then watch it with `gh run watch`. It passes when:
  - the run is green;
  - the job summary shows the rows written, or "no new trading data" if run on a non-trading day;
  - BigQuery `raw.prices` has a partition for the run's `load_date`.
- [ ] **Step 3: Paste the real query outputs** into the study guide's "Try it" (Task 8, Step 3), then commit with the message `docs: phase 3 real cloud outputs`.

---

**Phase 3 is done when:**
- CI is green on GitHub;
- one manual and one scheduled daily run are green;
- the BigQuery marts match the local counts;
- the study guide has the real outputs.

The demo is the green run history in GitHub Actions, the BigQuery tables, and the Dagster job graph.
