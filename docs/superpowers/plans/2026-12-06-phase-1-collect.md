# Phase 1 — Collect: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Land the IDX ticker universe (including delisted companies), a 5-year
daily price backfill, corporate actions and IDX daily trading summaries (foreign
flow) as raw Parquet. Expose all of it as queryable views in a local DuckDB
warehouse.

**Architecture:**
- A Python package `idx_signal`, with one module per source.
- Each source module fetches the data and writes raw Parquet partitioned by load
  date (or trade date for daily summaries), using one shared writer.
- DuckDB views read those Parquet files directly. Nothing is copied.
- A Typer CLI wires the steps together.
- No dbt or Dagster yet: those are phases 2 and 3.

**Tech stack:** Python 3.12, uv, pandas, pyarrow, yfinance, requests, duckdb,
typer, pytest, responses (HTTP mocking), ruff.

**Spec:** `docs/superpowers/specs/2026-12-06-idx-data-platform-design.md`.
This plan covers that spec's **Phase 1 (Collect)**. Later phases get their own
plans.

## Global constraints

- **Repo:** a new standalone git repository `idx-signal/`. It must not live
  inside the owner's home-directory git repo; run `git init` there in Task 1.
- **Python:** `>=3.12`, managed with `uv`.
- **No market data in git:** `data/` is in `.gitignore`. Tests use small
  hand-made fixtures under `tests/fixtures/`, never real downloaded data.
- **Backfill start:** `2021-12-01`. End: today (Asia/Jakarta).
- **Polite fetching:**
  - at least 1.0 s between IDX requests and 2.0 s between yfinance batches;
  - yfinance batches of at most 50 symbols;
  - at most 3 retries with exponential backoff (2, 4, 8 s);
  - a plain, honest User-Agent: `idx-signal/0.1 (personal research project)`.
  - Never impersonate a browser or work around bot protection. A 403 or an
    HTML challenge page means the source is blocked, and the manual-seed
    fallback is used.
- **Raw is append-only:** a file is written once per (source, partition,
  name). Re-running the same partition overwrites that one file (idempotent).
  Nothing is renamed or cleaned in raw; cleaning is phase 2.
- **Stock tickers:** IDX equity codes are exactly 4 uppercase letters
  (`^[A-Z]{4}$`). Warrants (`-W`), rights (`-R`) and other instruments are
  excluded from the universe.
- **Code is written to be studied:** short functions, docstrings that say
  *why*, and no clever one-liners.

## Review focus

These are failure modes the spec implies that ordinary task tests wouldn't
catch, most likely first. Each has a test in the task that owns the code.

1. **yfinance returns nothing for a symbol** (suspended or delisted): an empty
   or all-NaN block. That symbol is skipped and recorded in the coverage
   report; the backfill doesn't crash. *(Task 5)*
2. **Rate limit or network error midway through a ~950-ticker backfill:** the
   batch is retried with backoff. A rerun of the same load date skips symbols
   already written, so the backfill can be resumed. *(Tasks 2 and 5)*
3. **IDX answers with 403 or an HTML challenge page instead of JSON:** raises
   `SourceBlocked` with a message pointing to the manual seed. No HTML is
   written into raw. *(Task 2)*
4. **Weekend or holiday date for the trading summary:** an empty result
   writes no file and is not an error. Range backfills only request IHSG
   trading days. *(Task 6)*
5. **Time-zone shift:** yfinance returns a timestamp index in Asia/Jakarta.
   The stored `date` must be the Jakarta calendar date, not a UTC-shifted
   one. *(Task 5)*

---

## File structure

```
idx-signal/
  pyproject.toml
  .gitignore                     # data/, .venv/, __pycache__/
  README.md
  seeds/
    companies.csv                # manual fallback universe
    delisted.csv                 # hand-maintained delisting list
  src/idx_signal/
    __init__.py
    config.py                    # paths, dates, rate limits, user agent
    storage.py                   # write_raw / raw_exists
    http.py                      # polite_get, SourceBlocked
    universe.py                  # listed companies + delisted -> Universe frame
    prices.py                    # yfinance download -> prices + actions frames
    trading_summary.py           # IDX daily summary (foreign flow)
    warehouse.py                 # DuckDB connection + raw views
    coverage.py                  # coverage report
    cli.py                       # typer app
  tests/
    fixtures/                    # small JSON/CSV fixtures captured in Task 3
    test_storage.py  test_http.py  test_universe.py  test_prices.py
    test_trading_summary.py  test_warehouse.py  test_cli.py
  docs/
    sources.md                   # what each source returns, recon notes
    study/phase-1.md             # study guide
```

---

### Task 1: Project skeleton, config and raw writer

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/idx_signal/__init__.py`,
  `src/idx_signal/config.py`, `src/idx_signal/storage.py`
- Test: `tests/test_storage.py`

**Interfaces — produces:**
- `config.data_dir() -> Path`
  - Returns the env var `IDX_DATA_DIR` if set, else `<repo>/data`.
  - It is read at call time, so tests can monkeypatch it.
- `config.raw_dir() -> Path`: returns `data_dir() / "raw"`.
- `config.warehouse_path() -> Path`: returns
  `data_dir() / "warehouse.duckdb"`.
- `config.BACKFILL_START = date(2021, 12, 1)`, `config.TZ = "Asia/Jakarta"`
- `config.USER_AGENT`, `config.IDX_MIN_INTERVAL_S = 1.0`,
  `config.YF_BATCH_SIZE = 50`, `config.YF_BATCH_PAUSE_S = 2.0`,
  `config.MAX_RETRIES = 3`
- `storage.write_raw(df: pd.DataFrame, source: str, partition: str, name: str) -> Path`
  - Writes `raw_dir()/<source>/<partition>/<name>.parquet` atomically: write
    to `.tmp`, then `os.replace`.
  - `partition` is a hive-style string such as `load_date=2026-12-06`.
  - Adds a column `_loaded_at` (UTC timestamp).
- `storage.raw_exists(source: str, partition: str, name: str) -> bool`

- [ ] **Step 1: Write failing tests.**
  - `test_write_raw_creates_partitioned_file`: writes a 2-row frame and
    asserts the path ends `prices/load_date=2026-12-06/BBCA.parquet`; reading
    it back gives 2 rows plus a `_loaded_at` column.
  - `test_write_raw_overwrites_same_name`: writing 2 rows then 3 rows to the
    same name leaves 3 rows (idempotent).
  - `test_raw_exists`: false before writing, true after.

  Use the `tmp_path` fixture with `monkeypatch.setenv("IDX_DATA_DIR", ...)`.
- [ ] **Step 2: Run `uv run pytest tests/test_storage.py -v`.** Expected:
  FAIL (module not found).
- [ ] **Step 3: Implement** `pyproject.toml` (package `idx_signal` in
  `src/`, console script `idx = "idx_signal.cli:app"`), then `config.py` and
  `storage.py`.
- [ ] **Step 4: Run the tests.** Expected: 3 passed.
- [ ] **Step 5: Commit.** First run `git init`, then commit with the message
  `chore: project skeleton, config and raw writer`.

### Task 2: Polite HTTP client

**Files:**
- Create: `src/idx_signal/http.py`
- Test: `tests/test_http.py`

**Interfaces — produces:**
- `class SourceBlocked(RuntimeError)`
- `polite_get(url: str, params: dict | None = None, *, sleep: Callable[[float], None] = time.sleep) -> Any`
  - Returns parsed JSON.
  - Enforces `IDX_MIN_INTERVAL_S` between calls (module-level last-call
    time).
  - Retries on connection errors and 5xx, up to `MAX_RETRIES`, with 2/4/8 s
    backoff.
  - Raises `SourceBlocked` on 403, or on a 200 whose `Content-Type` isn't
    JSON. The message names the URL and says "use the manual seed in
    seeds/ — see docs/sources.md".

- [ ] **Step 1: Write failing tests, using `responses`, with an injected fake
  `sleep` that records the delays.**
  - `test_returns_json`
  - `test_403_raises_source_blocked`
  - `test_html_200_raises_source_blocked`: body `<html>challenge</html>`,
    content type `text/html`.
  - `test_retries_5xx_then_succeeds`: 500, then 500, then 200. Asserts the
    recorded sleeps include 2 and 4.
  - `test_gives_up_after_max_retries`: four 500s raise
    `requests.HTTPError`.
- [ ] **Step 2: Run `uv run pytest tests/test_http.py -v`.** Expected: FAIL.
- [ ] **Step 3: Implement `http.py`.**
- [ ] **Step 4: Run the tests.** Expected: 5 passed.
- [ ] **Step 5: Commit** with the message `feat: polite HTTP client with
  block detection`.

### Task 3: Source recon and fixtures (investigation task)

This task produces knowledge, not product code. The later parsers depend on
it.

**Files:**
- Create: `docs/sources.md`, `tests/fixtures/idx_companies.json`,
  `tests/fixtures/idx_trading_summary.json`,
  `tests/fixtures/idx_trading_summary_empty.json`, `seeds/companies.csv`,
  `seeds/delisted.csv`

- [ ] **Step 1: Probe the IDX listed-companies endpoint** with `polite_get`
  (once, by hand, in a Python shell):
  `https://www.idx.co.id/primary/ListedCompany/GetCompanyProfiles?start=0&length=9999`.
  Record in `docs/sources.md`:
  - whether it worked or was blocked;
  - the JSON shape (the top-level key holding the rows);
  - the field names for ticker, name, sector, board and listing date.
- [ ] **Step 2: Probe the trading-summary endpoint**
  `https://www.idx.co.id/primary/TradingSummary/GetStockSummary?date=YYYYMMDD&start=0&length=9999`
  for:
  - a recent trading day;
  - a Saturday;
  - a date about 5 years ago.

  Record:
  - the field names for ticker, volume, value, foreign buy and foreign
    sell (expected `StockCode`, `ForeignBuy`, `ForeignSell`), and whether
    the foreign figures are shares or rupiah;
  - what a non-trading day returns;
  - **how far back history is available.**
- [ ] **Step 3: Save trimmed fixtures** (5 rows each, real field names)
  from the responses. If blocked, hand-write fixtures from the field names in
  any public documentation, and mark them *unverified* in `docs/sources.md`.
- [ ] **Step 4: Create `seeds/companies.csv`.**
  - Columns: `ticker,name,sector,board,listing_date`.
  - Fill it from the IDX "Daftar Saham" export, downloaded by hand from the
    IDX website by the owner if the endpoint is blocked.
  - If the endpoint works, generate the file from it, so the seed is a
    snapshot.
- [ ] **Step 5: Create `seeds/delisted.csv`.**
  - Columns: `ticker,name,delisted_on,source_url`.
  - Fill it from IDX delisting announcements since 2021-12-01, gathered by
    hand.
  - Record in `docs/sources.md` how complete the list is believed to be.
- [ ] **Step 6: Commit** with the message `docs: source recon, fixtures and
  seeds`.

Done when `docs/sources.md` answers, for each source: does it work, what are
the fields, and how far back does history go.

### Task 4: Universe

**Files:**
- Create: `src/idx_signal/universe.py`
- Test: `tests/test_universe.py`

**Interfaces:**
- **Consumes:**
  - `http.polite_get` and `http.SourceBlocked`;
  - `storage.write_raw`;
  - the field names recorded in `docs/sources.md`;
  - the seed CSVs.
- **Produces:**
  - `UNIVERSE_COLUMNS = ["ticker", "name", "sector", "board", "listing_date", "delisted_on", "source"]`
  - `parse_companies(payload: dict) -> pd.DataFrame`: the API rows mapped to
    `UNIVERSE_COLUMNS`, with `delisted_on` set to NaT and `source="idx_api"`.
  - `load_seed_companies(path: Path) -> pd.DataFrame`: the same columns,
    with `source="seed"`.
  - `load_delisted(path: Path) -> pd.DataFrame`
  - `build_universe(listed: pd.DataFrame, delisted: pd.DataFrame) -> pd.DataFrame`
    - Union of listed and delisted companies.
    - Delisted rows get `delisted_on`.
    - A ticker in both keeps the listed row's attributes, with
      `delisted_on` from the delisted list.
    - Only `^[A-Z]{4}$` tickers are kept.
    - Sorted by ticker.
  - `refresh_universe(load_date: date) -> pd.DataFrame`
    1. Try the API.
    2. Write the raw API rows as-is with
       `write_raw(..., "idx_companies", f"load_date={d}", "companies")`.
    3. On `SourceBlocked`, log a warning and use the seed instead.
    4. Build the universe and write it with
       `write_raw(..., "universe", f"load_date={d}", "universe")`.
    5. Return it.

- [ ] **Step 1: Write failing tests.**
  - `test_parse_companies_maps_fields`: uses the fixture; asserts the
    columns equal `UNIVERSE_COLUMNS` and the first ticker matches the
    fixture.
  - `test_build_universe_filters_non_stock_codes`: input tickers `BBCA`,
    `BBCA-W`, `ABC`, `TLKM` give output `["BBCA", "TLKM"]`.
  - `test_build_universe_adds_delisted`: a delisted `XXXX` with
    `delisted_on=2023-05-01` appears, with that date.
  - `test_refresh_universe_falls_back_to_seed_when_blocked`: monkeypatch
    `polite_get` to raise `SourceBlocked`; the result's `source` column is
    all `"seed"` (ignoring delisted-only rows), and no `idx_companies` raw
    file exists.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement `universe.py`.**
- [ ] **Step 4: Run the tests.** Expected: 4 passed.
- [ ] **Step 5: Commit** with the message `feat: ticker universe with
  delisted companies and seed fallback`.

### Task 5: Prices and corporate actions

**Files:**
- Create: `src/idx_signal/prices.py`
- Test: `tests/test_prices.py`

**Interfaces:**
- **Consumes:**
  - `storage.write_raw` and `storage.raw_exists`;
  - the config batch and pause constants.
- **Produces:**
  - `to_yf_symbol(ticker: str) -> str`: `"BBCA"` becomes `"BBCA.JK"`.
  - `IHSG_SYMBOL = "^JKSE"`; it is stored under the ticker `"IHSG"`.
  - `PRICE_COLUMNS = ["ticker", "date", "open", "high", "low", "close", "adj_close", "volume"]`
  - `ACTION_COLUMNS = ["ticker", "date", "dividend", "split_ratio"]`
  - `reshape_download(raw: pd.DataFrame, symbol_to_ticker: dict[str, str]) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]`
    - Input: the output of `yf.download(..., group_by="ticker",
      auto_adjust=False, actions=True)`, with MultiIndex columns
      `(symbol, field)`.
    - Returns `(prices, actions, empty_tickers)`.
    - Prices: rows where all of OHLC are NaN are dropped.
    - `date` is the Asia/Jakarta calendar date.
    - Actions: only rows where the dividend is non-zero or the split is
      non-zero.
    - `empty_tickers`: tickers with no remaining price rows.
  - `backfill_prices(tickers: list[str], start: date, end: date, load_date: date, *, download=yf.download, sleep=time.sleep) -> list[str]`
    - Batches of `YF_BATCH_SIZE`.
    - Skips tickers where
      `raw_exists("prices", f"load_date={load_date}", ticker)` (resumable).
    - Per ticker, writes `prices/load_date=.../<TICKER>.parquet` and, if
      there are any actions, `actions/load_date=.../<TICKER>.parquet`.
    - Always includes IHSG.
    - Retries a failing batch up to `MAX_RETRIES`, with 2/4/8 s backoff.
    - Returns all empty tickers.

- [ ] **Step 1: Write failing tests.** Build the yfinance-shaped frame by hand
  in a helper `make_yf_frame()`.
  - `test_to_yf_symbol`
  - `test_reshape_long_format_and_columns`
  - `test_reshape_drops_all_nan_symbol_and_reports_it`: Review focus 1.
  - `test_reshape_keeps_jakarta_date`: the index is
    `2026-12-04 00:00+07:00`; the output `date` is `2026-12-04`. Review
    focus 5.
  - `test_reshape_actions_only_nonzero`
  - `test_backfill_skips_already_written_tickers`: pre-write `BBCA`; the
    fake `download` is called without `BBCA.JK`. Review focus 2.
  - `test_backfill_retries_failed_batch`: the fake `download` raises once,
    then succeeds; the recorded sleeps include 2.
  - `test_backfill_always_includes_ihsg`
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement `prices.py`.**
  - Call `download(symbols, start=start, end=end + 1 day, group_by="ticker",
    auto_adjust=False, actions=True, threads=True, progress=False)`.
  - The yfinance `end` is exclusive, hence the extra day.
- [ ] **Step 4: Run the tests.** Expected: 8 passed.
- [ ] **Step 5: Commit** with the message `feat: price and corporate-action
  backfill`.

### Task 6: IDX trading summary (foreign flow)

**Files:**
- Create: `src/idx_signal/trading_summary.py`
- Test: `tests/test_trading_summary.py`

**Interfaces:**
- **Consumes:**
  - `http.polite_get`;
  - `storage.write_raw` and `storage.raw_exists`;
  - the field names in `docs/sources.md`.
- **Produces:**
  - `parse_summary(payload: dict, trade_date: date) -> pd.DataFrame`
    - All fields kept as-is (raw), plus a `trade_date` column.
    - An empty payload gives an empty frame.
  - `collect_day(trade_date: date) -> int`
    - Fetches one day and writes
      `trading_summary/trade_date=YYYY-MM-DD/summary.parquet`.
    - Writes nothing if there are no rows.
    - Returns the row count.
  - `backfill_summaries(trading_days: list[date], *, skip_existing: bool = True) -> dict[date, int]`
    - Stops at the first `SourceBlocked` and re-raises it after logging how
      many days were done.

- [ ] **Step 1: Write failing tests.**
  - `test_parse_summary_keeps_fields_and_adds_date`: uses the fixture; the
    fixture's `ForeignBuy` and `ForeignSell` columns (or the names
    recorded) are present.
  - `test_collect_day_empty_writes_nothing`: uses the empty fixture;
    returns 0 and no file exists. Review focus 4.
  - `test_backfill_skips_existing_days`
  - `test_backfill_stops_on_block_and_keeps_progress`: day 1 succeeds,
    day 2 raises `SourceBlocked`. Day 1's file exists and the error
    propagates.
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement `trading_summary.py`.**
- [ ] **Step 4: Run the tests.** Expected: 4 passed.
- [ ] **Step 5: Commit** with the message `feat: IDX daily trading summary
  collection`.

### Task 7: Warehouse views and coverage report

**Files:**
- Create: `src/idx_signal/warehouse.py`, `src/idx_signal/coverage.py`
- Test: `tests/test_warehouse.py`

**Interfaces — produces:**
- `warehouse.connect(path: Path | None = None) -> duckdb.DuckDBPyConnection`
  (defaults to `warehouse_path()`).
- `warehouse.create_raw_views(con) -> list[str]`
  - Creates schema `raw` and, for each source directory under `raw_dir()`
    that has files, a view `raw.<source>` over
    `read_parquet('<raw_dir>/<source>/*/*.parquet', hive_partitioning=true, union_by_name=true)`.
  - Returns the view names. Sources without files get no view (no error).
- `coverage.coverage_report(con) -> pd.DataFrame`
  - One row per universe ticker: `ticker`, `delisted_on`, `first_price_date`,
    `last_price_date`, `price_rows`, `has_prices`.
  - Uses the latest `load_date` of `raw.universe` and all of `raw.prices`.
- `coverage.summary(report: pd.DataFrame) -> dict`
  - Keys: `tickers`, `with_prices`, `delisted`, `delisted_with_prices`.

- [ ] **Step 1: Write failing tests.**
  - `test_views_created_only_for_present_sources`
  - `test_view_reads_hive_partition_column`: `raw.prices` has a
    `load_date` column.
  - `test_coverage_flags_ticker_without_prices`: the universe has `BBCA` and
    `XXXX`, prices only `BBCA`, so `XXXX` has `has_prices=False`.
  - `test_summary_counts_delisted_coverage`
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement both modules.**
- [ ] **Step 4: Run the tests.** Expected: 4 passed.
- [ ] **Step 5: Commit** with the message `feat: DuckDB raw views and
  coverage report`.

### Task 8: CLI and the real backfill

**Files:**
- Create: `src/idx_signal/cli.py`
- Test: `tests/test_cli.py`

**Interfaces — produces:** the Typer `app` with these commands:
- `idx universe`: runs `refresh_universe(today)`.
- `idx backfill-prices [--start 2021-12-01] [--end today]`
  - Uses the latest universe's tickers.
  - Prints the count of empty tickers.
- `idx collect-flow [--date today]`
- `idx backfill-flow [--start] [--end]`
  - Trading days are taken from the IHSG dates in `raw.prices`.
  - If IHSG prices are missing, it exits with code 1 and the message "run
    backfill-prices first".
- `idx init-warehouse`: runs `create_raw_views` and prints the view names.
- `idx coverage`: prints the summary dict and writes
  `data/coverage_report.csv`.

- [ ] **Step 1: Write failing tests,** using `typer.testing.CliRunner` with
  the source functions monkeypatched.
  - `test_backfill_flow_requires_prices`: exit code 1 and the message
    contains "backfill-prices".
  - `test_coverage_command_writes_csv`
- [ ] **Step 2: Run the tests.** Expected: FAIL.
- [ ] **Step 3: Implement `cli.py`.**
- [ ] **Step 4: Run the full suite with `uv run pytest -v`, then
  `uv run ruff check`.** Expected: all tests pass and ruff is clean.
- [ ] **Step 5: Real run (manual verification), in order:**
  1. `uv run idx universe`
  2. `uv run idx backfill-prices`. Expect roughly 20–40 minutes.
  3. `uv run idx backfill-flow --start <earliest date found in Task 3>`
  4. `uv run idx init-warehouse`
  5. `uv run idx coverage`

  Passes when:
  - `raw.prices` holds ≥ 900 tickers, with `last_price_date` within 3
    trading days of today for active tickers;
  - IHSG rows run from 2021-12-01;
  - the coverage summary is pasted into `docs/sources.md`.
- [ ] **Step 6: Commit** with the message `feat: CLI for phase 1 collection`.

### Task 9: README and study guide

**Files:**
- Create: `README.md`, `docs/study/phase-1.md`

- [ ] **Step 1: Write `README.md`:**
  - what the project is (one paragraph from the spec's intent);
  - setup (`uv sync`);
  - the Task 8 run order;
  - the Phase 1 architecture diagram (sources → raw Parquet → DuckDB views);
  - known limitations: delisted coverage numbers, sources that are blocked.
  - **Daily flow until phase 3,** only if Task 3 found the trading summary
    can't be fetched for past dates:
    - a step telling the owner to run `uv run idx collect-flow` each
      evening;
    - an example `crontab` line for 18:00 WIB on weekdays.

    Until automation lands in phase 3, any day that is missed is lost.
- [ ] **Step 2: Write `docs/study/phase-1.md`.** Sections:
  - **What we built**, in plain words.
  - **Walk the code:**
    - one paragraph per module, in data-flow order: config, storage, http,
      universe, prices, trading_summary, warehouse, coverage, cli.
  - **Why these choices,** each with the alternative it beat:
    - raw append-only Parquet versus inserting into tables;
    - views versus copies;
    - idempotent, resumable backfill;
    - a seed fallback versus evading bot protection;
    - excluding warrants and rights;
    - survivorship bias and why delisted stocks matter.
  - **Try it:** 5 DuckDB queries for the owner to run and read. Examples:
    - IHSG yearly return;
    - the top 10 by average daily value traded in 2025;
    - tickers with a split;
    - foreign net buy for BBCA last month;
    - delisted tickers without prices.
  - **Interview questions:** 8 questions with short answers. Examples:
    - What does idempotent mean here, and why does it matter?
    - Why keep raw data unmodified?
    - How would you resume a failed backfill?
- [ ] **Step 3: Check that every query in "Try it" runs** in
  `duckdb data/warehouse.duckdb` and returns rows. Fix any that don't.
- [ ] **Step 4: Commit** with the message `docs: README and phase 1 study
  guide`.

---

**Phase 1 is done when:**
- all tests pass;
- the real backfill has run;
- the coverage summary is recorded;
- the study guide queries return rows.

The phase 1 demo is the owner running the study-guide queries.
