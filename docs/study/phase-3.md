# Phase 3 study guide: automating the pipeline

Written for you, the owner, to read before an interview. Jargon is explained
the first time it appears. Everything here was checked against the code as of
the Phase 3 commits; the file names tell you where to look.

## What we built

Phases 1 and 2 ran by hand on your laptop: you ran `idx backfill-prices`, then
`idx transform`. Phase 3 makes the data refresh itself every weekday and keeps
a copy in the cloud.

- **A daily update** (`prices.update_prices`). Instead of downloading ten years
  of history again, it fetches only the last few days for every stock plus the
  IHSG index, and re-downloads the full history only for stocks that need it.
- **A BigQuery copy of the raw layer** (`cloud.py`). BigQuery is Google's cloud
  SQL warehouse, the cloud equivalent of the DuckDB file. The same dbt models
  now run on either: `--target dev` is DuckDB on your laptop, `--target prod`
  is BigQuery.
- **A five-step job** (`pipeline.py`) built with **Dagster**, a tool for
  describing a job as a graph of steps ("ops"). We use it only for the graph
  and a local web UI, not for scheduling.
- **Two GitHub workflows** (`.github/workflows/`). `ci.yml` runs lint and tests
  on every push. `daily.yml` runs the job at 11:00 UTC (18:00 in Jakarta, after
  the IDX close) Monday to Friday. The schedule is a **cron** expression, the
  classic compact way to say "when to run": `0 11 * * 1-5` reads as minute 0,
  hour 11, any day of month, any month, days of week 1 to 5 (Monday to Friday).
  GitHub cron uses UTC.
- **A cheap, safe setup**: a service account with two narrow roles, a USD 1
  budget alert, and everything inside BigQuery's free allowance (see
  `docs/setup/google-cloud.md`).

The data flow of one production run:

```
refresh_universe_op   ->  update_prices_op  ->  load_to_bigquery_op
 (ticker list)             (Yahoo: new days,      (raw files -> BigQuery
                            full reloads)          raw.* partitions)
                                 |                        |
                                 +-----> transform_op <---+   (dbt build)
                                 |            |
                                 +-----> summary_op <---------+
```

What it cannot do yet: no strategies, backtests or signals (later phases), and
the first cloud run is done by the owner's one-off `idx cloud-bootstrap`, not by
the schedule.

## Walk the code

### `prices.update_prices` (the daily fetch)

Read it top to bottom; the docstring is a good summary. Step by step:

1. **Window.** `start = today - DAILY_WINDOW_DAYS` (10 days). If the caller
   passes `since` (the newest IHSG date already loaded), the start becomes the
   earlier of that and `since + 1 day`, so after an outage longer than 10 days
   the window widens to cover the gap. Why: the staging models stitch new rows
   onto each stock's last loaded day, so there must be no hole.
2. **Polite download.** `_download_batches` sends 50 symbols at a time with a
   2-second pause (`config.YF_BATCH_SIZE`, `YF_BATCH_PAUSE_S`), the same rules
   as the backfill. `_download_with_retry` tries again with 2, 4, 8 second
   waits and then re-raises, so a failure is loud, not silent.
3. **Holiday check.** IHSG (the index, ticker `IHSG`, Yahoo symbol `^JKSE`)
   trades on every IDX trading day and the job runs after the close. If IHSG
   has no row for `today`, it is a weekend or holiday: return
   `UpdateResult(no_new_data=True)` and write nothing. **Padding check:**
   `_is_padded_row` catches the case where Yahoo does not omit a holiday but
   repeats yesterday's close with zero volume; that is also "no new data".
4. **Blocking check.** If at least half (`BLOCKED_SHARE = 0.5`) of the stocks
   that were recently active have no row for today although IHSG does, Yahoo is
   probably blocking or failing us, not suspending half the exchange. We raise
   `FetchLooksBlocked` and the run fails loudly instead of loading a half-empty
   day. "Recently active" (`expected_active`) comes from BigQuery
   (`cloud.recently_active_tickers`: stocks with a trade on any of the 5 latest
   trading days). On the very first run the marts do not exist yet, so the set
   is empty and the check is off. Locally (`--target dev`) the check is off as
   well.
5. **Who gets a full reload.** `full = stocks with a dividend or split in the
   window` plus `needs_full` (stocks with no full-history load yet, for example
   a new listing or the first run). Why: Yahoo restates a stock's entire
   adjusted history when a dividend or split happens, so a few new daily rows
   would sit next to stale `adj_close` numbers. Re-downloading the whole
   history for just those stocks fixes it. Their full download starts at
   `config.BACKFILL_START` and goes through `_write_batch`, the same writer the
   backfill uses, which tags the rows `load_kind = "full"`.
6. **Everyone else** gets their window rows written with
   `load_kind = "daily"`. Each stock gets one file per `load_date`: either its
   full history or its window rows, never both. A leftover actions file from an
   earlier same-day run is deleted for stocks that ended up daily.
7. It returns an `UpdateResult`: `no_new_data`, `daily_tickers`,
   `full_tickers`, `empty_tickers`, `rows_written` (daily rows only).

A detail worth knowing: stocks that Yahoo has no data for (the 58 "empty"
tickers from Phase 1) never get a prices file, so they count as "needing a full
load" and are retried every day. It is cheap, and they simply come back empty.

### `cloud.py` (raw layer in BigQuery)

- `client()` builds the BigQuery client from the `GCP_PROJECT_ID` environment
  variable and **ADC (Application Default Credentials)**: the standard
  lookup Google's libraries do for credentials. The code never reads or prints
  a key. If the variable is missing it stops with a pointer to the setup guide.
- `ensure_dataset` creates the `raw` dataset in the chosen location
  (`asia-southeast2`, Jakarta, unless `BQ_LOCATION` says otherwise).
- `_load_dir` loads one local `load_date=...` folder into one **partition** of
  `raw.<source>`. A partition is a slice of a table (here one slice per
  `load_date`) that BigQuery can replace on its own. The load uses
  `WRITE_TRUNCATE` on the partition decorator (`table$YYYYMMDD`), meaning
  "replace what is in this one slice". If the table does not exist yet, a
  decorator would fail, so the first load goes to the bare table name, which
  creates it partitioned by `load_date`.
- `prepare` adds the `load_date` column (the folder name is not inside the
  files), fills a missing `load_kind` with `full` (Phase 1 files predate that
  column and were all full loads), and converts date columns to real Python
  dates so BigQuery makes them `DATE`, not timestamps. `date_schema` pins
  those columns explicitly, because an all-empty column such as `delisted_on`
  would otherwise be guessed as text.
- `load_day` loads all three sources for one day; `bootstrap` loads every local
  partition (the one-off backfill of the cloud).
- Three small queries feed `update_prices`: `recently_active_tickers` (the
  blocking check), `tickers_with_full_load` (who needs a full history; missing
  `load_kind` counts as full) and `latest_ihsg_date` (where the window starts).
  They return empty/None if the tables do not exist yet, which is the
  first-run case.

### `pipeline.py` (the Dagster job)

`daily_job` is five **ops** (Dagster's word for a step) wired in order. Each op
is a thin wrapper around a normal function, so the real logic stays testable
without Dagster.

1. `refresh_universe_op`: refreshes the ticker list (new listings,
   delistings).
2. `update_prices_op`: for `prod` it asks BigQuery the three questions above;
   for `dev` it reads the same facts from the local DuckDB files (no blocking
   check). Then it calls `update_prices`.
3. `load_to_bigquery_op`: `prod` only, and skipped when `no_new_data`. Pushes
   today's raw files with `cloud.load_day`.
4. `transform_op`: skipped when `no_new_data`. Runs `dbt build` for the chosen
   target (models and tests together; a failing test fails the run).
5. `summary_op`: renders Markdown ("Rows written", "Full reloads", ...) and
   appends it to the file named by `GITHUB_STEP_SUMMARY`, which GitHub shows on
   the run page; locally it just prints it.

`idx daily` (in `cli.py`) builds the run config, executes the job in-process
and turns any failure into one readable line plus exit code 1. A non-zero exit
code is what makes the GitHub workflow turn red.

### The workflows

- `ci.yml`: on every push and pull request, install with `uv sync --locked`
  (exact versions from the lockfile), then `ruff format --check`, `ruff check`
  and `pytest`. It needs no secret: tests use fakes for BigQuery and Yahoo.
  `permissions: contents: read` and `timeout-minutes: 15` keep it harmless and
  cheap.
- `daily.yml`: the schedule above plus `workflow_dispatch` (a "Run workflow"
  button) for manual runs. A `concurrency` group named `daily` stops two runs
  overlapping; a new run waits rather than cancelling one that is mid-write.
  The key from the repository secret `GCP_SA_KEY` is handed to
  `google-github-actions/auth`, which writes it to a temporary file and sets
  `GOOGLE_APPLICATION_CREDENTIALS` so ADC finds it. Then
  `uv run idx daily --target prod` runs with `GCP_PROJECT_ID` and `BQ_LOCATION`
  from repository variables. `timeout-minutes: 45` stops a stuck run eating
  free minutes. If any step fails, a final `if: failure()` step adds a hint to
  the run page. **Email on failure** is GitHub's own behaviour: for scheduled
  runs it emails the user who last edited the cron line, provided Actions
  notifications are on.

### The staging stitching rule (`stg_prices.sql`, `stg_actions.sql`)

In BigQuery `raw.prices` now holds a mix of **full** loads (a stock's whole
history, in one download) and **daily** loads (a few days). Staging has to pick
the right rows, per stock:

1. `base_load` = the stock's newest **full** load.
2. `base_end` = the last date in that load.
3. Keep every row of `base_load`, plus rows from later loads dated **on or
   after** `base_end` (`>=`). The "on" matters: a backfill run during trading
   hours may store a partial last bar for `base_end`, and a later daily load
   must be able to correct it, so on that one date the newest load wins.
4. If a date is still duplicated, the newest `load_date` wins (tie-break:
   `_loaded_at`).

A stock with no full load keeps all its daily rows (a warn test lists such
stocks). A missing `load_kind` counts as `full`. `stg_actions` uses the same
rule, but actions files only exist for stocks that have an action, so it takes
"newest full load" and "its end date" from the stock's prices loads: the
actions and prices of one download share a `load_date` and a kind.

Why this keeps the prices consistent is the heart of the design, covered next.

## Why these choices

### BigQuery raw tables versus Cloud Storage

We could have uploaded the Parquet files to Cloud Storage (Google's file
store) and queried them from there. We load them into BigQuery tables instead.
Raw tables in BigQuery are partitioned, so one day can be replaced on its own,
and dbt (the Phase 2 tool) works natively against BigQuery tables. With
only files, we would still need an engine in front of them, and one more
service to set up and secure. The local Parquet files remain the source of
truth: BigQuery is a rebuildable copy, so a bad day in the cloud can be fixed by
reloading, and the free tier is enough because the data is small.

### Partition truncation gives idempotency

**Idempotent** means "running it twice has the same effect as running it once".
That matters because the job will sometimes be rerun (a manual run, a retry
after a failure, two runs on one day). Loading to the partition decorator with
`WRITE_TRUNCATE` replaces that day's slice instead of appending, so a rerun
never duplicates rows. Locally, a ticker's file for a given `load_date` is
simply overwritten. Staging's "newest load wins" rule is the second safety net.

### Stateless full reload on actions, and the adjustment basis

Yahoo's `adj_close` is adjusted **backwards from the day you download**. After
a dividend, every older `adj_close` changes; after a split, older prices change
too. So rows from two different downloads can sit on different bases and
produce fake jumps if glued together.

The design rule is: *everything up to `base_end` comes from one download, and a
later row is only appended when nothing happened since.* How the code
guarantees "nothing happened since": the daily window reaches back to the
stock's last loaded day (the `since` widening), and any dividend or split
inside that window sends the stock to the full-reload path, which becomes its
new `base_load`. So an appended daily row never has an action after it, and its
basis equals the base's.

"Stateless" means the job does not keep a record of what it did last time. Each
run just asks BigQuery what exists (`tickers_with_full_load`,
`latest_ihsg_date`) and decides from that, so a missed run or a manual run
cannot get the state out of step. The cost is that a stock with an action is
reloaded in full on every run while the action is inside the window (about 8
trading days). That is intended and cheap.

### The holiday and blocking checks

The two checks catch two different failures that look the same ("lots of
missing rows") but need opposite responses. If IHSG itself has no row, it is a
holiday: succeed quietly and write nothing. If IHSG has a row but half the
stocks do not, something is wrong with the fetch: fail loudly so you hear about
it, and do not load a half-empty day. Never working around blocking (no
rotating proxies, no spoofing) is also a project rule from Phase 1.

### GitHub cron versus a Dagster daemon

A Dagster schedule needs an always-on "daemon" process, which means a server
that runs 24/7. For a job that takes minutes once a day, that is wasteful and
costs money. GitHub Actions runs the job on a fresh machine, for free within
its monthly allowance, and then the machine disappears. The trade-offs we
accept: GitHub cron can start a few minutes late, and GitHub may pause
scheduled workflows in a repository with no activity for 60 days. Dagster
stays as a graph and a local UI.

### OAuth with ADC versus key paths

dbt's `prod` profile uses `method: oauth`, which means "use ADC", and the
Python code uses ADC through `bigquery.Client`. There is no key path in any
file. On your laptop ADC comes from `gcloud auth application-default login`
(your own account); in Actions the auth step creates it from the secret. The
same code works in both places and there is nothing to leak in the repo.

### Least privilege

The service account has two roles only (`bigquery.dataEditor`,
`bigquery.jobUser`), the workflows have `permissions: contents: read`, CI
has no secrets, and `.gitignore` blocks key files. If the key leaks, the
damage is limited to this project's BigQuery data, which can be rebuilt. The
next step up is Workload Identity Federation (GitHub proves who it is and gets
a short-lived token, so no key exists), described in the setup guide.

## Try it

### 1. Run the daily job locally

```
uv run idx daily --target dev
```

What happens, from the code: it refreshes the universe; looks at your local
DuckDB files to see which stocks lack a full load and where the newest IHSG
date is; calls Yahoo for the window (so it needs the network); skips the
BigQuery step; runs `dbt build` on DuckDB; prints a summary. It ends with
"Daily run succeeded." or a one-line failure message. Run it after a weekday
close to get new rows, or on a weekend to see the "no new trading data" path.
On a machine with no local data it first does a full-history download of every
stock, like `idx backfill-prices`, so expect it to take a while. Do not run it
twice at once: DuckDB allows one process on the file.

### 2. Open the Dagster UI

```
uv run --with dagster-webserver dagster dev -m idx_signal.pipeline
```

Open the URL it prints (usually http://localhost:3000), choose the job
`daily_job` and look at the five ops and their order. (This was checked to
start and serve the page. `--with dagster-webserver` is needed because the
project installs `dagster` but not its web UI package.) Stop it with Ctrl-C.
Running from the UI means filling in each op's `target` and `load_date`;
`idx daily` does that for you.

### 3. BigQuery queries (after the first cloud run)

Run these in the BigQuery console (https://console.cloud.google.com/bigquery),
replacing `<PROJECT_ID>`.

**Row counts per mart**

```sql
select 'fct_daily_price' as mart, count(*) as n from `<PROJECT_ID>.marts.fct_daily_price`
union all
select 'dim_date', count(*) from `<PROJECT_ID>.marts.dim_date`
union all
select 'dim_company', count(*) from `<PROJECT_ID>.marts.dim_company`
```

(real output added after the first cloud run)

**The latest IHSG date** (where the next daily fetch starts from)

```sql
select max(date) as latest_ihsg_date
from `<PROJECT_ID>.raw.prices`
where ticker = 'IHSG'
```

(real output added after the first cloud run)

**Stocks fully reloaded in the latest run**

```sql
select ticker, load_date, count(*) as rows_loaded
from `<PROJECT_ID>.raw.prices`
where load_kind = 'full'
  and load_date = (select max(load_date) from `<PROJECT_ID>.raw.prices`)
group by ticker, load_date
order by ticker
```

(real output added after the first cloud run)

## Interview questions

1. **Why does the daily job fetch only a 10-day window, and what if it was down
   for two weeks?** Fetching ten years daily would be slow and impolite to
   Yahoo. The window is wider than a long weekend plus a missed run. After a
   longer outage the job asks BigQuery for the newest IHSG date (`since`) and
   starts the window the day after it, so there is never a gap.

2. **Why re-download a stock's whole history when it pays a dividend?** Yahoo
   restates every older `adj_close` when a dividend or split happens. New daily
   rows next to old ones would be on different bases. A full reload of just
   that stock fixes it, and staging then treats it as the new base load.

3. **How does staging decide which rows to keep, and why `>=` on `base_end`?**
   Per stock: all rows of the newest full load, plus rows from later loads
   dated on or after that load's last date; newest load wins on duplicates. The
   "or equal" lets a later daily load correct a partial last bar left by a
   backfill run during trading hours.

4. **What does idempotent mean here and how is it achieved?** A rerun gives the
   same result as one run. BigQuery loads use `WRITE_TRUNCATE` on one day's
   partition, so the day is replaced, not appended; local files are overwritten
   per `load_date`; staging keeps the newest load for each date.

5. **How do you tell a holiday from Yahoo blocking you?** If IHSG has no row
   (or a padded zero-volume repeat), it is a holiday: succeed with no new data.
   If IHSG has a row but at least half the recently active stocks do not, raise
   `FetchLooksBlocked`, which fails the run so nothing half-empty is loaded.

6. **Why GitHub Actions cron instead of a Dagster schedule?** A Dagster schedule
   needs an always-on daemon, which costs money for a job that takes minutes a
   day. GitHub starts a fresh machine, runs the job and throws it away, free
   within the monthly allowance. Cost: cron can start a little late and
   inactive repositories can have schedules paused.

7. **How does the pipeline authenticate to Google, and where could it be
   safer?** Code and dbt use Application Default Credentials: the library
   finds credentials itself, so no key path appears in code. On a laptop that
   is your own login; in Actions it is a service-account key stored as an
   encrypted secret, written to a temp file by the auth action. Safer: Workload
   Identity Federation, which has no long-lived key at all.

8. **How did you keep cost and blast radius small?** Data volume stays inside
   BigQuery's free allowance (confirmed on Google's pricing page), a USD 1
   budget alert emails early (it does not cap spending), workflows have
   timeouts, and the robot has only two BigQuery roles in one project with
   read-only workflow tokens. A leaked key can only touch rebuildable BigQuery
   data.
