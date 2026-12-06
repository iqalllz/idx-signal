# Phase 2 — Model: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the raw Phase 1 data into clean, tested tables with a dbt project:

- **Staging:** deduplicated and typed copies of the raw data.
- **`dim_date`:** an IDX trading calendar.
- **`dim_company`:** one row per company.
- **`fct_daily_price`:** one row per ticker per trading day, with Yahoo prices, as-traded prices, total-return-adjusted prices, a "real trade" flag and a daily return.

A single `idx transform` command runs it all.

**Architecture:**

- The dbt project lives in `transform/` and uses the dbt-duckdb adapter.
- Sources are the `raw.*` views that `warehouse.create_raw_views` already creates in `data/warehouse.duckdb`.
- dbt writes:
  - staging models as **views** in schema `staging`;
  - marts as **tables** in schema `marts`.
- A small Python module, `idx_signal.transform`, runs dbt in-process with `dbtRunner`, pointing it at the warehouse path from `config`.
- Integration tests build a made-up raw dataset in a temp directory, run `dbt build` on it, and assert on the marts. They are the TDD loop for the SQL.

**Tech stack:** dbt-core with dbt-duckdb (the latest versions uv resolves together), dbt_utils, DuckDB 2.x, plus everything from Phase 1.

**Spec:** `docs/superpowers/specs/2026-12-06-idx-data-platform-design.md`. This plan covers that spec's **Phase 2 (Model)**. Foreign flow is postponed by the owner, so there is no `fct_foreign_flow`.

## Facts established from the real data (2026-12-06)

These were checked against `data/warehouse.duckdb` and drive the decisions below. The executor does not need to re-check them.

**Yahoo prices are split-adjusted:**
- Yahoo's `open/high/low/close` are already adjusted for splits.
- *BMRI* has a 2:1 split on 2023-04-04, but its close is continuous across it (5162.5, then 5262.5, then 5200).
- *RDTX* shows non-tick prices such as 643.75 before its 20:1 split on 2026-11-24. Those are impossible on IDX.
- So `close` is not the price people actually traded at.

**Dividends are only in `adj_close`:**
- `adj_close / close` is a dividend factor of 1 or less, and is never above 1.0001.
- `close × volume` (value traded in rupiah) does not change under split adjustment, so it is a safe liquidity measure.

**Splits:**
- 93 split rows; ratios below 1 are reverse splits (BBRM 0.667, NETV 0.5).
- Odd ratios (MEGA 1.744, SPMA 1.13) are Yahoo encoding rights issues or stock dividends as splits. They are used as given.
- Every split date has a price row for that ticker.

**Dates:**
- IHSG has 1203 dates, 2021-12-01 to 2026-12-04.
- Every stock price date is one of the IHSG dates.
- IHSG has one zero-volume day (2022-05-11). It is still a trading day.

**Zero-volume and inconsistent rows:**
- 62,705 rows have `volume = 0` and `open = close` and `high = low`. These are Yahoo padding suspended stocks.
- 43 rows have open or close outside `[low, high]`. That is a Yahoo data glitch, real but rare.

**Columns that need casting or tidying:**
- `raw.universe.sector` has DuckDB type `"NULL"` (it is all null).
- `raw.universe.delisted_on` is a TIMESTAMP.
- BWPT and MBMA have `board = ''`.

## Global constraints

- **Portable SQL** (the spec plans a BigQuery production target in Phase 3):
  - Use only standard SQL with window functions, `CAST(x AS type)`, and dbt's cross-database macros (`dbt.datediff`, `dbt.date_trunc`, `dbt.type_*`).
  - No DuckDB-only syntax:
    - no `::` casts, list or struct functions, `arg_max`/`arg_min` or `QUALIFY`;
    - no `EXCLUDE`/`REPLACE` in `SELECT *`;
    - no `date_part('dow')`, because day-of-week numbering differs between engines.
- **Materialisations:** staging models are views in schema `staging`; marts are tables in schema `marts`. A `generate_schema_name` macro makes the schema names exactly `staging` and `marts`, not `main_staging`.
- **One dbt project, at `transform/`.**
  - `profiles.yml` sits inside `transform/` (no `~/.dbt`).
  - Profile `idx_signal` has a single target, `dev`: type duckdb, `path: "{{ env_var('IDX_WAREHOUSE_PATH') }}"`, threads 4.
- **The warehouse path always comes from `config.warehouse_path()`,** which honours `IDX_DATA_DIR`. dbt never hard-codes a path.
- **Generated files:** `transform/target/`, `transform/logs/` and `transform/dbt_packages/` go in `.gitignore`.
- **No real market data in git.** Tests use small made-up data written with `storage.write_raw` under a temp `IDX_DATA_DIR`.
- **Code and SQL are written to be studied.**
  - Each model starts with a comment block saying what one row is and why the model exists.
  - Each column gets a description in the YAML.
  - Use CTEs with plain names; no clever SQL.
- **Phase 1 commands keep working unchanged.**

## Review focus

These are failure modes the spec implies but ordinary tests might miss, most likely first. Each one has a test in the task that owns it.

1. **The same (ticker, date) loaded on two load dates.** Staging must keep exactly one row: the one from the latest `load_date`, with ties broken by the latest `_loaded_at`. *(Task 2)*
2. **Split arithmetic direction.**
   - The split takes effect *on* its ex-date, so rows on and after the split date already show post-split prices.
   - As-traded prices before the split are `close × ratio`. Getting this backwards or off by one day silently corrupts every later backtest.
   - The test covers a 2:1 split, a reverse split (0.5), and two splits on the same ticker. *(Task 4)*
3. **Padded zero-volume rows.**
   - They must keep `has_trade = false`.
   - Their `return_1d` must not become null: it should come out as 0 where the price is flat.
   - They must not break the `dim_company.last_trade_date` calculation. *(Tasks 3 and 4)*
4. **Delisted-only universe rows** (no board, no listing date, no prices) and **listed tickers with no prices** must still get a `dim_company` row with `has_prices = false`, and must not fail any test. *(Task 3)*
5. **Running `idx transform` before any raw data exists** must give a clear message ("run `idx universe` and `idx backfill-prices` first") and exit code 1. It must not end in a dbt compilation stack trace. *(Task 5)*

---

## File structure

```
idx-signal/
  transform/                       # the dbt project
    dbt_project.yml
    profiles.yml
    packages.yml                   # dbt_utils
    macros/generate_schema_name.sql
    models/
      staging/
        _sources.yml               # source 'raw': universe, prices, actions
        _staging.yml               # column docs + tests
        stg_universe.sql
        stg_prices.sql
        stg_actions.sql
      marts/
        _marts.yml                 # column docs + tests
        dim_date.sql
        dim_company.sql
        fct_daily_price.sql
  src/idx_signal/
    transform.py                   # run_dbt(...) via dbtRunner
    cli.py                         # + `idx transform`
  tests/
    dbt_fixtures.py                # builds the made-up raw dataset
    test_transform.py              # dbt build on fixtures, asserts on marts
  docs/study/phase-2.md
  README.md                        # + Phase 2 section
```

---

### Task 1: dbt project skeleton and runner

**Files:**
- Create:
  - `transform/dbt_project.yml`, `transform/profiles.yml`, `transform/packages.yml`;
  - `transform/macros/generate_schema_name.sql`;
  - `transform/models/staging/_sources.yml`;
  - `src/idx_signal/transform.py`;
  - `tests/dbt_fixtures.py`, `tests/test_transform.py`.
- Modify: `pyproject.toml` (add `dbt-core`, `dbt-duckdb`) and `.gitignore`.

**Interfaces:**
- **Consumes:**
  - `config.warehouse_path()` and `config.data_dir()`;
  - `warehouse.connect` and `warehouse.create_raw_views`;
  - `storage.write_raw`.
- **Produces:**
  - `transform.PROJECT_DIR: Path`: the repo's `transform/` directory, resolved relative to the package the same way `config` finds the repo root.
  - `transform.run_dbt(args: list[str]) -> bool`
    - Sets `IDX_WAREHOUSE_PATH = str(config.warehouse_path())` in `os.environ`.
    - Runs `dbtRunner().invoke(args + ["--project-dir", PROJECT_DIR, "--profiles-dir", PROJECT_DIR])`.
    - Returns `result.success`.
    - It does not print dbt's output itself; dbt logs to stdout.
  - `transform.ensure_packages() -> None`
    - Runs `dbt deps` once, only if `transform/dbt_packages/dbt_utils` is missing.
  - `tests/dbt_fixtures.py: build_raw_fixture(load_date: str = "2026-12-06") -> None`
    - Writes a small made-up universe, prices and actions with `storage.write_raw` into the current `IDX_DATA_DIR`.
    - Then calls `warehouse.create_raw_views` on `warehouse.connect()` and closes the connection.
    - Later tasks extend it; its contents are fixed in Task 2.
  - A pytest fixture `built_warehouse` (module scope) in `test_transform.py`:
    1. Points `IDX_DATA_DIR` at a temp dir from `tmp_path_factory`, using
       `pytest.MonkeyPatch.context()` (`tmp_path` and `monkeypatch` are
       function-scoped).
    2. Calls `build_raw_fixture()`, `ensure_packages()`, then `run_dbt(["build"])`, and asserts it succeeded.
    3. Yields a **read-only** DuckDB connection to the built warehouse.

- [ ] **Step 1: Add the dependencies.** Run `uv add dbt-core dbt-duckdb` and add the three `.gitignore` lines (`transform/target/`, `transform/logs/`, `transform/dbt_packages/`).
- [ ] **Step 2: Write the failing test** `test_dbt_debug_connects`. It sets `IDX_DATA_DIR` to `tmp_path`, calls `build_raw_fixture()`, and asserts `run_dbt(["debug"])` is `True`.
- [ ] **Step 3: Run `uv run pytest tests/test_transform.py -v`.** Expected: FAIL (module `idx_signal.transform` not found).
- [ ] **Step 4: Create the dbt project files.**
  - `dbt_project.yml`: name `idx_signal`, profile `idx_signal`. Staging models are `+materialized: view` with `+schema: staging`; marts are `+materialized: table` with `+schema: marts`.
  - `profiles.yml`: as in Global constraints.
  - `packages.yml`: `dbt-labs/dbt_utils`, pinned to the newest 1.x that `dbt deps` accepts with the installed dbt-core.
  - `generate_schema_name.sql`: use `custom_schema_name` when it is given, otherwise `target.schema`.
  - `_sources.yml`: source `raw`, schema `raw`, with tables `universe`, `prices` and `actions`.
    - On `prices`: `loaded_at_field: _loaded_at` and `freshness: {warn_after: {count: 4, period: day}}`.
    - Four days covers a weekend plus one day.
- [ ] **Step 5: Implement `transform.py`.**
- [ ] **Step 6: Run the test.** Expected: PASS. Then run the full suite once with `uv run ruff format --check && uv run ruff check && uv run pytest -q`.
- [ ] **Step 7: Commit** with the message `feat: dbt project skeleton and in-process runner`.

### Task 2: Staging models

**Files:**
- Create: `transform/models/staging/stg_universe.sql`, `stg_prices.sql`, `stg_actions.sql` and `_staging.yml`.
- Modify: `tests/dbt_fixtures.py` and `tests/test_transform.py`.

**Interfaces:**
- **Produces:**
  - `staging.stg_universe`
    - One row per ticker, from the **latest** `load_date` of `raw.universe` only.
    - Columns:
      - `ticker` (varchar), `name` (varchar);
      - `sector` (`CAST(sector AS varchar)`, so always varchar);
      - `board` (varchar, `NULLIF(TRIM(board), '')`);
      - `listing_date` (date);
      - `delisted_on` (`CAST(... AS date)`);
      - `source` (varchar).
  - `staging.stg_prices`
    - One row per (ticker, date), deduplicated with `ROW_NUMBER() OVER (PARTITION BY ticker, date ORDER BY load_date DESC, _loaded_at DESC) = 1`.
    - Columns: `ticker`, `date`, `open`, `high`, `low`, `close`, `adj_close`, `volume` (`CAST AS bigint`), `is_index` (`ticker = 'IHSG'`), `load_date`.
  - `staging.stg_actions`
    - The same deduplication.
    - Columns: `ticker`, `date`, `dividend`, `split_ratio`.

**The fixture dataset (fixed here; later tasks only append to it):**

- **IHSG** has 8 trading days:
  - 2026-01-05 to 2026-01-08 (Mon–Thu), then 2026-01-12 to 2026-01-15 (Mon–Thu).
  - 2026-01-09 (Fri) is a made-up holiday.
  - Closes 7000, 7010, …, 7070. Volume 1e9, except 0 on 2026-01-07, mirroring the real 2022-05-11 day.
- **AAAA** has all 8 days.
  - It has a 2:1 split on 2026-01-08 (`split_ratio` 2.0).
  - Yahoo-style split-adjusted closes are 100, 101, 102, 103, 104, 105, 106, 107.
  - `adj_close` equals `close × 0.95` before the dividend date 2026-01-13 and `close × 1.0` from then on. The action row is `dividend` 5.0 on 2026-01-13.
  - Volume is 1000 every day.
- **BBBB** has all 8 days, with a reverse split 0.5 on 2026-01-06 and a 4:1 split on 2026-01-14.
  - Closes are all 200 with `adj_close = close` (no dividends), and volume is
    500.
  - Days 2026-01-12 and 2026-01-13 are padding: volume 0, with open, high, low and close all 200.
- **CCCC** is in the universe with board `''` and has no prices.
- **DDDD** is delisted-only: in the delisted list with `delisted_on` 2025-06-30, and no prices.
- **Duplicate across load dates.** A second load of AAAA on 2026-01-05, written under `load_date=2026-12-07` with open, high, low and close all **999**, `adj_close` 999 × 0.95 and volume 1000, must win over the first load. The earlier load_date row (close 100) must lose.

  Ruling: this makes the "latest wins" rule visible in a test. The real pipeline would re-download identical values.
- **Universe partitions:** two `raw.universe` partitions. The old one (2026-12-05) contains `ZZZZ`, which must not appear in `stg_universe`. The new one (2026-12-06) contains AAAA, BBBB, CCCC and DDDD.

- [ ] **Step 1: Extend `build_raw_fixture`** to write the dataset above.
- [ ] **Step 2: Write the failing tests** (they use `built_warehouse`):
  - `test_stg_universe_latest_load_only_and_board_blank_to_null`: tickers are `{AAAA, BBBB, CCCC, DDDD}`, and CCCC's board is NULL.
  - `test_stg_prices_latest_load_wins`: AAAA on 2026-01-05 has close 999, and `count(*)` for (AAAA, 2026-01-05) is 1. Review focus 1.
  - `test_stg_types`: `typeof(sector)` is VARCHAR, and `delisted_on` is DATE.
- [ ] **Step 3: Run the tests.** Expected: FAIL (the models don't exist yet).
- [ ] **Step 4: Write the three models and `_staging.yml`.**
  - YAML descriptions for every column.
  - Tests:
    - `stg_universe.ticker` is unique and not null;
    - `dbt_utils.unique_combination_of_columns` on `[ticker, date]` for `stg_prices` and `stg_actions`;
    - not null on `stg_prices` `ticker`, `date`, `close`, `volume`.
- [ ] **Step 5: Run the tests.** Expected: PASS. Then run the full suite.
- [ ] **Step 6: Commit** with the message `feat: dbt staging models with latest-load deduplication`.

### Task 3: `dim_date` and `dim_company`

**Files:**
- Create: `transform/models/marts/dim_date.sql`, `dim_company.sql` and `_marts.yml`.
- Modify: `tests/test_transform.py`.

**Interfaces:**
- **Produces:**
  - `marts.dim_date`
    - One row per IDX trading day, defined as **every date IHSG has a row** (whatever its volume).
    - Columns:
      - `date`;
      - `trading_day_index`: 1-based `ROW_NUMBER()` by date;
      - `prev_trading_date` and `next_trading_date` (LAG/LEAD; null at the ends);
      - `year`, `month`, `quarter` (from `EXTRACT`);
      - `is_month_end_trading_day`: true when `next_trading_date` is null or falls in a different month.
  - `marts.dim_company`
    - One row per `stg_universe` ticker.
    - Columns:
      - `ticker`, `name`, `sector`, `board`, `listing_date`, `delisted_on`;
      - `is_delisted`: `delisted_on IS NOT NULL`;
      - `is_special_monitoring`: `board = 'Pemantauan Khusus'`;
      - `first_price_date` and `last_price_date`: min and max of `stg_prices.date`;
      - `last_trade_date`: max date where `volume > 0`;
      - `trading_days_with_volume`;
      - `has_prices`.
    - Tickers with no prices get NULL dates, 0 counts and `has_prices = false`.

- [ ] **Step 1: Write the failing tests.**
  - `test_dim_date_calendar`:
    - 8 rows, and 2026-01-09 is absent;
    - `trading_day_index` runs 1..8;
    - `prev_trading_date` of 2026-01-12 is 2026-01-08;
    - 2026-01-07 is present even though IHSG volume is 0 that day.
  - `test_dim_company_padding_and_missing`:
    - BBBB's `last_trade_date` is 2026-01-15 and `trading_days_with_volume` is 6;
    - CCCC and DDDD have `has_prices = false`;
    - DDDD has `is_delisted = true`. Review focus 4.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Write both models and `_marts.yml`.**
  - YAML descriptions for every column.
  - Tests:
    - `dim_date.date` and `trading_day_index` are unique and not null;
    - `dim_company.ticker` is unique and not null;
    - `dim_company.board` has `accepted_values` of Utama, Pengembangan, Pemantauan Khusus and Akselerasi, with `severity: warn`, because IDX may add boards.
- [ ] **Step 4: Run the tests.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit** with the message `feat: trading calendar and company dimension`.

### Task 4: `fct_daily_price`

**Files:**
- Create: `transform/models/marts/fct_daily_price.sql`.
- Modify: `transform/models/marts/_marts.yml` and `tests/test_transform.py`.

**Interfaces:**
- **Consumes:** `stg_prices`, `stg_actions` and `dim_date`.
- **Produces:** `marts.fct_daily_price`
  - One row per `stg_prices` row (stocks **and** IHSG, with an `is_index` flag).
  - Columns:
    - `ticker`, `date`, `trading_day_index` (joined from `dim_date`), `is_index`;
    - `open`, `high`, `low`, `close`, `volume`: as Yahoo gives them, split-adjusted;
    - `value_traded`: `close * volume`, in rupiah; unchanged by split adjustment;
    - `has_trade`: `volume > 0`;
    - `split_factor_after`: the product of `split_ratio` over this ticker's splits with `split_date > date`; 1.0 when there are none;
    - `open_traded`, `high_traded`, `low_traded`, `close_traded`: price × `split_factor_after`, i.e. the price that actually printed on IDX;
    - `volume_traded`: `volume / split_factor_after`, in shares as actually traded;
    - `adj_factor`: `adj_close / close`, the dividend adjustment;
    - `adj_open`, `adj_high`, `adj_low`: price × `adj_factor`; and `adj_close`;
    - `return_1d`: `adj_close / LAG(adj_close)` over (ticker by date), minus 1; NULL on each ticker's first row.

  **The split factor algorithm** (portable; the signature and tests don't pin it down):
  1. Left-join each price row to that ticker's split on the same date, using `ln_ratio = LN(split_ratio)`, or 0 when there is no split.
  2. Compute `split_factor_after = EXP(COALESCE(SUM(ln_ratio) OVER (PARTITION BY ticker ORDER BY date ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING), 0))`.
  3. Only actions with `split_ratio > 0` count; zero means no split.

  **Assumption, documented in the YAML:** Yahoo adjusts volume for splits the same way as price, so `volume_traded` undoes it. `value_traded` doesn't depend on this assumption.

- [ ] **Step 1: Write the failing tests.**
  - `test_split_as_traded_prices`: Review focus 2.
    - AAAA (2:1 on 2026-01-08): `split_factor_after` is 2.0 on 2026-01-05 through 2026-01-07, and 1.0 from 2026-01-08 on.
    - AAAA's `close_traded` on 2026-01-06 is 202.0.
    - BBBB (0.5 on 2026-01-06, 4.0 on 2026-01-14):
      - factor 2.0 on 2026-01-05 (0.5 × 4);
      - 4.0 from 2026-01-06 to 2026-01-13;
      - 1.0 on 2026-01-14 and 2026-01-15.
    - BBBB's `volume_traded` on 2026-01-05 is 250.
  - `test_dividend_adjustment`: AAAA's `adj_factor` is 0.95 (to within 1e-9) before 2026-01-13 and 1.0 from then on.
  - `test_padding_rows_flagged_and_return_zero`: Review focus 3.
    - BBBB has `has_trade = false` on 2026-01-12 and 2026-01-13;
    - its `return_1d` there is 0.0, not NULL;
    - the first row per ticker has a NULL `return_1d`.
  - `test_value_traded_and_index_flag`:
    - AAAA's `value_traded` on 2026-01-06 is 101 × 1000;
    - IHSG rows have `is_index = true` and a non-null `trading_day_index`.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Write `fct_daily_price.sql`** and its YAML: descriptions for every column, plus tests.
  - `dbt_utils.unique_combination_of_columns` on `[ticker, date]`.
  - Not null on `ticker`, `date`, `trading_day_index`, `close`, `split_factor_after` and `adj_factor`.
  - `relationships`: `date` to `dim_date.date`, and `ticker` to `dim_company.ticker` with `config: {where: "not is_index"}`.
  - `dbt_utils.expression_is_true`:
    - `high >= low`: **error**;
    - `close > 0`: error;
    - `volume >= 0`: error;
    - `adj_factor <= 1.0001`: error;
    - `low <= close and close <= high and low <= open and open <= high`: **warn**. The real data has 43 Yahoo glitch rows, and the test exists to report them, not to block.
- [ ] **Step 4: Run the tests.** Expected: PASS. Then run the full suite.
- [ ] **Step 5: Commit** with the message `feat: daily price fact with as-traded and adjusted prices`.

### Task 5: `idx transform` command and the real build

**Files:**
- Modify: `src/idx_signal/cli.py` and `tests/test_cli.py`.

**Interfaces:**
- **Consumes:**
  - `transform.run_dbt` and `transform.ensure_packages`;
  - `warehouse.connect` and `warehouse.create_raw_views`;
  - `cli.NO_UNIVERSE_MESSAGE` from Phase 1, if it is still the shared constant. Read `cli.py`.
- **Produces:** the command `idx transform [--select TEXT]`.
  1. Opens the warehouse, runs `create_raw_views` and **closes the connection**, so DuckDB's file lock is released before dbt opens the file.
  2. If `raw.universe` or `raw.prices` is missing, exits 1 with "run `idx universe` and `idx backfill-prices` first". Review focus 5.
  3. Calls `ensure_packages()`.
  4. Runs `run_dbt(["build"] + (["--select", select] if select else []))`.
  5. Exits 0 on success and 1 on failure, with a one-line summary pointing at dbt's output above.

- [ ] **Step 1: Write the failing tests,** with `run_dbt` and `ensure_packages` monkeypatched.
  - `test_transform_requires_raw_data`: an empty `IDX_DATA_DIR` gives exit code 1 and the message.
  - `test_transform_runs_build_and_passes_select`: `--select fct_daily_price` reaches `run_dbt` as `["build", "--select", "fct_daily_price"]`.
  - `test_transform_exit_code_on_failure`: when `run_dbt` returns False, the exit code is 1.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement the command.**
- [ ] **Step 4: Run the full suite with `uv run ruff format --check && uv run ruff check && uv run pytest -q`.** Expected: everything passes.
- [ ] **Step 5: The real build (manual verification).** Run `uv run idx init-warehouse && uv run idx transform` against the real `data/`. It passes when:
  - dbt reports **0 errors**;
  - the only warnings are the open/close-inside-range test (about 43 rows), plus any `board` accepted-values warning;
  - `marts.fct_daily_price` has the same number of rows as distinct (ticker, date) pairs in `raw.prices`, 1,011,496 today;
  - `marts.dim_date` has 1203 rows;
  - `marts.dim_company` has 975 rows;
  - BMRI's `close_traded` on 2023-04-03 is about 2 × its `close`, about 10,525.

  Record these numbers in the commit message body.
- [ ] **Step 6: Commit** with the message `feat: idx transform command`.

### Task 6: README, study guide and lineage graph

**Files:**
- Create: `docs/study/phase-2.md`.
- Modify: `README.md`.

- [ ] **Step 1: Add a Phase 2 section to `README.md`.** It covers:
  - the `idx transform` run order (after the Phase 1 commands);
  - what the marts are;
  - how to view the lineage graph: `uv run dbt docs generate --project-dir transform --profiles-dir transform`, then `uv run dbt docs serve --project-dir transform --profiles-dir transform`, with `IDX_WAREHOUSE_PATH` set as `transform.run_dbt` sets it (show the exact export line);
  - "query the marts, not raw" guidance that replaces the Phase 1 "filter to the latest load_date" advice.
- [ ] **Step 2: Write `docs/study/phase-2.md`.** It follows the Phase 1 guide's format:
  - **What we built.**
  - **Walk the code:** each model in lineage order, plus `transform.py` and the CLI command.
  - **Why these choices:**
    - dbt versus Python scripts;
    - views for staging versus tables for marts;
    - latest-load deduplication;
    - why Yahoo's close is not the traded price;
    - the split-factor window, with the BMRI example as a worked calculation;
    - dividends live only in `adj_close`;
    - why `value_traded` is the safe liquidity measure;
    - why portable SQL (BigQuery in Phase 3);
    - warn-level versus error-level tests.
  - **Try it:** 5 queries on the real marts, with real output shown:
    1. BMRI around its split, showing `close` against `close_traded`;
    2. the top 10 by 2025 average `value_traded` where `has_trade`;
    3. stocks whose `last_trade_date` is more than 30 trading days before the last calendar date (use `dim_date.trading_day_index`);
    4. the 43 glitch rows from the warn test;
    5. IHSG yearly return from `return_1d`, compounded per year.
  - **Interview questions:** 8, each with a short answer.
- [ ] **Step 3: Run every "Try it" query** against `data/warehouse.duckdb` with `read_only=True`, and paste in the real output.
- [ ] **Step 4: Run the full suite** with `uv run ruff format --check && uv run ruff check && uv run pytest -q`.
- [ ] **Step 5: Commit** with the message `docs: phase 2 README section and study guide`.

---

**Phase 2 is done when:**
- all tests pass;
- `idx transform` builds the real marts with 0 errors;
- the Task 5 Step 5 numbers are recorded;
- the study guide queries return the real rows shown.

The Phase 2 demo is the dbt docs lineage graph plus the study-guide queries.
