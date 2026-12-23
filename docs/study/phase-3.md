# Phase 3 study guide: automating the pipeline

Written for you, the owner, to read before an interview. Jargon is explained
the first time it appears. Everything here was checked against the code as of
the Phase 3 commits; the file names tell you where to look.

## What we built

Phases 1 and 2 ran by hand on your laptop: you ran `idx backfill-prices`, then
`idx transform`. Phase 3 makes the data refresh itself every weekday and keeps
the production data in the cloud.

- **A daily update** (`prices.update_prices`). Instead of downloading ten years
  of history again, it fetches only the last few days for every stock plus the
  IHSG index, and re-downloads the full history only for stocks that need it.
- **The raw layer in MotherDuck** (`cloud.py`). MotherDuck is DuckDB
  running as a cloud service: the same engine and SQL as the file on your
  laptop, with the data stored on their servers. The same dbt project runs on
  either: `--target dev` is the local DuckDB file, `--target prod` is
  MotherDuck. Both are DuckDB targets (`dbt-duckdb`); only the path differs.
- **A five-step job** (`pipeline.py`) built with **Dagster**, a tool for
  describing a job as a graph of steps ("ops"). We use it only for the graph
  and a local web UI, not for scheduling.
- **Two GitHub workflows** (`.github/workflows/`). `ci.yml` runs lint and tests
  on every push. `daily.yml` asks for a run at 11:17 UTC (18:17 in Jakarta,
  after the IDX close) Monday to Friday; GitHub may start it many hours late
  (see "When the run starts late"). The schedule is a **cron** expression, the
  classic compact way to say "when to run": `17 11 * * 1-5` reads as minute 17,
  hour 11, any day of month, any month, days of week 1 to 5 (Monday to Friday).
  GitHub cron uses UTC. Three more cron lines are retries (see "When the run
  does not start at all").
- **A cheap, safe setup**: the free MotherDuck Lite plan with no card (it
  throttles instead of billing, as far as the plan's terms say; see
  https://motherduck.com/product/pricing/), one access token kept in a GitHub secret and
  your Keychain (see `docs/setup/motherduck.md`).

The data flow of one production run:

```
refresh_universe_op   ->  update_prices_op  ->  load_to_cloud_op
 (ticker list)             (Yahoo: new days,      (raw files -> MotherDuck
                            full reloads)          raw.* tables)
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

1. **Window.** It ends on `last_day`, the last day that can have end-of-day
   prices (`config.last_evening_jakarta()`: the Jakarta date from 17:00 on,
   the day before until then). `start = last_day - DAILY_WINDOW_DAYS` (10
   days). If the caller
   passes `since` (the newest IHSG date already loaded), the start becomes the
   earlier of that and `since + 1 day`, so after an outage longer than 10 days
   the window widens to cover the gap. Why: the staging models stitch new rows
   onto each stock's last loaded day, so there must be no hole.
2. **Polite download.** `_download_batches` sends 50 symbols at a time with a
   2-second pause (`config.YF_BATCH_SIZE`, `YF_BATCH_PAUSE_S`), the same rules
   as the backfill. `_download_with_retry` tries again with 2, 4, 8 second
   waits and then re-raises, so a failure is loud, not silent.
3. **Which day is the newest?** IHSG (the index, ticker `IHSG`, Yahoo symbol
   `^JKSE`) trades on every IDX trading day, so its newest real row is the
   newest trading day (`_newest_trading_day`). **Padding check:**
   `_is_padded_row` catches the case where Yahoo does not omit a holiday but
   repeats the previous close with zero volume; such a row does not count and
   is not loaded. A row with no close at all counts only if stocks traded that
   day (see "When the run starts late"). If the newest day is not newer than `since`, everything is
   already loaded (a weekend or holiday): return
   `UpdateResult(no_new_data=True)` and write nothing. If it is newer, load it,
   even when it is not `last_day` itself: an earlier run missed it.
4. **Blocking check.** If at least half (`BLOCKED_SHARE = 0.5`) of the stocks
   that were recently active have no row for that newest day although IHSG does, Yahoo is
   probably blocking or failing us, not suspending half the exchange. We raise
   `FetchLooksBlocked` and the run fails loudly instead of loading a half-empty
   day. "Recently active" (`expected_active`) comes from MotherDuck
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

### `cloud.py` (raw layer in MotherDuck)

- `database_path()` decides where the cloud database lives: `md:idx_signal`
  (the `md:` prefix means MotherDuck; the name can be changed with
  `MOTHERDUCK_DATABASE`), or a local file when `IDX_CLOUD_PATH` is set, which
  is how the tests run without a network. The name is checked to be plain
  letters, digits and underscores because it is written into SQL.
- `connect()` opens the database. The token comes from the `MOTHERDUCK_TOKEN`
  environment variable and is passed in the connection config, never in the
  path string, so it cannot appear in a path or an error message. A missing
  token stops with a pointer to the setup guide; a failed connection raises
  one fixed message, not the driver's text. It creates the database on first
  use.
- `_load_dir` loads one local `load_date=...` folder into the table
  `raw.<source>`. DuckDB reads the local Parquet files and MotherDuck stores
  the rows (this split is called **hybrid execution**: the read happens on your
  machine, the storage in the cloud). The whole day is one **transaction**
  (all-or-nothing): `DELETE ... WHERE load_date = ...`, then `INSERT`. A rerun
  therefore replaces the day instead of duplicating it, and a failure rolls
  back so the old rows stay. If the table does not exist yet it is created from
  the first day's `SELECT`; if the files have a new column, the table gains it
  (`ALTER TABLE ... ADD COLUMN`).
- `_select_sql` shapes the rows: it adds the `load_date` column (the folder
  name is not inside the files), fills a missing `load_kind` with `full`
  (Phase 1 files predate that column and were all full loads), and casts date
  columns to real `DATE`s. The casts are explicit because an all-empty column
  such as `delisted_on` would otherwise be guessed as text.
- `load_day` loads all three sources for one day; `bootstrap` loads every local
  partition (the one-off backfill of the cloud).
- Three small queries feed `update_prices`: `recently_active_tickers` (the
  blocking check), `tickers_with_full_load` (who needs a full history; missing
  `load_kind` counts as full) and `latest_ihsg_date` (where the window starts).
  The last two take `before=load_date`, so a same-day re-run does not count
  what an earlier run of the same day loaded (see "One transaction").
  They return empty/None if the tables do not exist yet, which is the
  first-run case.

### `pipeline.py` (the Dagster job)

`daily_job` is five **ops** (Dagster's word for a step) wired in order. Each op
is a thin wrapper around a normal function, so the real logic stays testable
without Dagster.

1. `refresh_universe_op`: refreshes the ticker list (new listings,
   delistings).
2. `update_prices_op`: for `prod` it asks MotherDuck the three questions above;
   for `dev` it reads the same facts from the local DuckDB files (no blocking
   check). Then it calls `update_prices`.
3. `load_to_cloud_op`: `prod` only, and skipped when `no_new_data`. Pushes
   this run's raw files with `cloud.load_day`.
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
  and `pytest`. It needs no secret: tests use a local DuckDB file in place of
  MotherDuck, and fake Yahoo.
  `permissions: contents: read` and `timeout-minutes: 15` keep it harmless and
  cheap.
- `daily.yml`: the schedule above plus `workflow_dispatch` (a "Run workflow"
  button) for manual runs. A `concurrency` group named `daily` stops two runs
  overlapping; a new run waits rather than cancelling one that is mid-write.
  The only secret is `MOTHERDUCK_TOKEN`, handed as an environment variable to
  the one step that runs `uv run idx daily --target prod`; no other step can
  read it. `timeout-minutes: 45` stops a stuck run eating
  free minutes. If any step fails, a final `if: failure()` step adds a hint to
  the run page. **Email on failure** is GitHub's own behaviour: for scheduled
  runs it emails the user who last edited the cron line, provided Actions
  notifications are on.

### The staging stitching rule (`stg_prices.sql`, `stg_actions.sql`)

In MotherDuck `raw.prices` now holds a mix of **full** loads (a stock's whole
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

### Why MotherDuck and not BigQuery

The first plan used Google BigQuery. Two things ended it. Google Cloud will not
run BigQuery on a project without a billing account, which means putting a
payment card on file, and the owner has none. The no-card alternative, the
BigQuery sandbox, expires its tables after 60 days, which would silently delete
a warehouse that is supposed to be permanent. MotherDuck's free Lite plan needs
no card, keeps the data, and, as far as its terms say, throttles instead of billing if a
limit is passed (check https://motherduck.com/product/pricing/ for the current Lite limits).

It is also a better fit for the project. MotherDuck is DuckDB in the cloud, so
we keep one SQL dialect and one dbt adapter: the same dbt project has two
DuckDB targets, `dev` (a local file) and `prod` (`md:idx_signal`). The loader
is plain DuckDB SQL instead of a separate client library. The local Parquet
files hold the bootstrap-era history, and the data is small enough for the
free plan. See "Where the raw data lives" below for what that does and does
not protect.

### Where the raw data lives

Be precise about this, because it is easy to get wrong. The daily job runs on
a GitHub machine that is thrown away afterwards. It writes the day's Parquet
files there, loads them into MotherDuck, and the machine disappears. So:

- Up to the one-off `idx cloud-bootstrap`, the laptop's Parquet files are the
  source of truth and MotherDuck holds a copy.
- From the runner's first scheduled run onward, those days' raw rows (daily
  windows and any full reloads) exist **only in MotherDuck**
  (`idx_signal.raw.*`). The laptop never receives them.
- So MotherDuck is not a rebuildable copy of the laptop files. Rebuilding the
  cloud database from the laptop would lose every day loaded by the runner.
  Re-running `cloud-bootstrap` is safe (it only replaces the partitions the
  laptop has and never deletes cloud-only ones), but it cannot recreate them.
- A possible later addition is a command that pulls cloud days back to local
  Parquet (a DuckDB `COPY ... TO ... (FORMAT parquet, PARTITION_BY ...)`). It
  is not built yet. A workflow artifact is no substitute: artifacts expire
  (at most 90 days).

### One transaction gives idempotency

**Idempotent** means "running it twice has the same effect as running it once".
That matters because the job will sometimes be rerun (a manual run, a retry
after a failure, two runs on one day). Each (source, day) load is one
transaction: delete that day's rows from `raw.<source>`, insert them again from
the files, commit. A rerun replaces the day instead of appending, and if the
insert fails the rollback keeps the earlier rows. BigQuery did the same job
with a partition truncate (replace one slice of a table with
`WRITE_TRUNCATE`); a DuckDB table has no partition to swap, so delete plus
insert inside a transaction is the equivalent. Locally, a ticker's file for a
given `load_date` is simply overwritten. Staging's "newest load wins" rule is
the second safety net.

There is one trap. A run replaces its **whole** `load_date`, and one
`load_date` can hold several trading days (a catch-up). Suppose the first run
of the day catches up a month. If the second run took "the newest date loaded"
as its starting point, it would fetch only the normal 10 days, replace the
partition with them and delete the rest of the month. So `latest_ihsg_date`
and `tickers_with_full_load` ignore the current `load_date`: the second run
starts from the same facts as the first and fetches at least the same days.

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
run just asks MotherDuck what exists (`tickers_with_full_load`,
`latest_ihsg_date`) and decides from that, so a missed run or a manual run
cannot get the state out of step. The cost is that a stock with an action is
reloaded in full on every run while the action is inside the window (about 8
trading days). That is intended and cheap.

### The holiday and blocking checks

The two checks catch two different failures that look the same ("lots of
missing rows") but need opposite responses. If IHSG has rows in the window
but none newer than what is loaded, it is a holiday or weekend: succeed
quietly and write nothing.
If IHSG has no row anywhere in the window (Yahoo usually answers a throttled
request with empty data, not an error), a holiday cannot explain it: the fetch
looks blocked, so fail loudly. If IHSG has a row but half the
stocks do not, something is wrong with the fetch: fail loudly so you hear about
it, and do not load a half-empty day. Never working around blocking (no
rotating proxies, no spoofing) is also a project rule from Phase 1.

### When the run starts late

GitHub does not promise when a scheduled run starts. In December 2026 the
18:00 run started at 05:11 and 07:14 Jakarta time, every night. The first
version of the job asked Yahoo for "today", the Jakarta date. After midnight
that is a day whose market has not opened, so IHSG had no row for it, the job
called it a holiday, and it threw away the finished day it had just
downloaded. With every run late, no day would ever have been loaded.

The fix separates two dates that used to be one:

- **`load_date`**: the day we fetched. It names the raw folder and partition.
- **`last_evening_jakarta()`**: the last day that can have end-of-day prices.
  Before 17:00 that is yesterday.

| Run starts (Jakarta) | `load_date` | Prices up to |
|---|---|---|
| Tue 8 Dec 18:17 (on time) | 8 Dec | 8 Dec |
| Wed 9 Dec 05:11 | 9 Dec | 8 Dec |
| Wed 9 Dec 11:00 | 9 Dec | 8 Dec |
| Sat 12 Dec 05:00 (Friday's run) | 12 Dec | Fri 11 Dec |

The 11:00 row matters: the market is open then, and Yahoo already serves a
half-finished bar for the 9th. Asking only up to the 8th keeps it out.

**A quirk that only shows up in late runs.** On the morning after a trading
day, Yahoo can have the index's open, high and low but not its close (seen for
9 Dec 2026 at 07:30 on the 10th), while all the stocks are complete. From the
index we mostly need the *date* (it is the trading calendar), so the day is
loaded if stocks traded on it, with the close left empty (`NULL`), as Yahoo
sent it. The `not_null` test on `close` therefore covers stocks only. The next
run downloads the same days again and its newer row fills the gap.

Two things this does not solve. If Yahoo restates a stock's history for a
split before the split day's own bar is in our window, that stock's new daily
rows sit on the new basis until the next run sees the split and reloads it in
full. And the data still arrives late: only the result is right, not the hour.

### When the run does not start at all

On 9 and 10 December 2026 GitHub never started the scheduled run. Nothing was
wrong in the repository: the schedule was active and a run started by hand
worked. GitHub simply does not guarantee scheduled runs. This failure is
silent, because the Telegram alert is a step *inside* the run.

So the workflow asks for four starts an evening instead of one: 18:17, 19:47,
21:23 and 05:41 Jakarta time. This is only safe because the job is
**idempotent**: doing it twice gives the same result as doing it once. Prices
for a day replace that day's rows, and a digest that was sent is recorded in
`signals.digests`, so a second run finds nothing left to send. The shared
concurrency group keeps two starts from running at the same time.

The last start is after midnight in Jakarta on purpose. It still works for the
evening before, and it comes before the 09:00 open, when the entries in the
digest can still be acted on.

What this does not solve: GitHub could skip all four. The stronger fix is to
let something other than GitHub's scheduler press "Run workflow", because runs
started that way have always begun at once. It needs an outside account holding a GitHub
key, so it was left out until the retries prove not to be enough.

### GitHub cron versus a Dagster daemon

A Dagster schedule needs an always-on "daemon" process, which means a server
that runs 24/7. For a job that takes minutes once a day, that is wasteful and
costs money. GitHub Actions runs the job on a fresh machine, for free within
its monthly allowance, and then the machine disappears. The trade-offs we
accept: GitHub cron can start many hours late, and GitHub may pause
scheduled workflows in a repository with no activity for 60 days. Dagster
stays as a graph and a local UI.

### Token handling

One secret exists: the MotherDuck access token. In code it is read only from
the `MOTHERDUCK_TOKEN` environment variable and passed in the connection
config, never in the path string, and a failed connection raises a fixed
message so the token cannot leak through an error. dbt's `prod` profile gets
the same variable through the environment. In GitHub it is a repository
secret, set on the single step that needs it. On your laptop it lives in the
macOS Keychain.

How it gets there matters (the setup guide has the exact commands). You paste
the token once, at a hidden `read -rs` prompt, and the command feeds it to
`security -i` through standard input, so it is never on a command line. Three
traps, all met during bring-up: `security add-generic-password ... -w` with no
value uses its own hidden prompt, which keeps only the first 128 characters of
a roughly 500-character token; copying any command overwrites the clipboard,
so a token fetched later with `pbpaste` can be the wrong text; and a length
check that only says "a few hundred" would not notice a cut-off. The guide
therefore sets the GitHub secret from the Keychain
(`security find-generic-password ... -w | gh secret set ...`) and checks the
stored value's length (about 500) and its three dot-separated parts without
printing it. Tests use `IDX_CLOUD_PATH`, a local file, so no token is needed.

### Least privilege

The workflows have `permissions: contents: read`, CI has no secrets, and the
daily workflow exposes the token to one step only. `.gitignore` blocks key
files. The token is full access to the MotherDuck account. That account holds
only public market data, but not only a copy of it (see "Where the raw data
lives"), so guard the token. A leaked token is revoked in one click (Settings,
Access Tokens) and replaced in both places.

## Try it

### 1. Run the daily job locally

```
uv run idx daily --target dev
```

What happens, from the code: it refreshes the universe; looks at your local
DuckDB files to see which stocks lack a full load and where the newest IHSG
date is; calls Yahoo for the window (so it needs the network); skips the
cloud step; runs `dbt build` on DuckDB; prints a summary. It ends with
"Daily run succeeded." or a one-line failure message. Run it after a weekday
close (from 17:00 Jakarta time) to get that day's rows, or on a weekend to see the "no new trading data" path.
On a machine with no local data it first does a full-history download of every
stock, like `idx backfill-prices`, so expect it to take a while. Do not run it
twice at once: DuckDB allows one process on the file.

### 2. Open the Dagster UI

```
uv run dagster dev -m idx_signal.pipeline
```

Open the URL it prints (usually http://localhost:3000), choose the job
`daily_job` and look at the five ops and their order. (This was checked to
start and serve the page; the web UI package `dagster-webserver` is in the
dev dependencies.) Stop it with Ctrl-C.
Running from the UI means filling in each op's `target` and `load_date`;
`idx daily` does that for you.

### 3. MotherDuck queries

Run these in the MotherDuck web app (https://app.motherduck.com) or with the
DuckDB CLI after `ATTACH 'md:idx_signal'`. The database is `idx_signal` unless
you set `MOTHERDUCK_DATABASE`.

**Row counts per mart**

```sql
select 'fct_daily_price' as mart, count(*) as n from idx_signal.marts.fct_daily_price
union all
select 'dim_date', count(*) from idx_signal.marts.dim_date
union all
select 'dim_company', count(*) from idx_signal.marts.dim_company
```

Real output after `idx cloud-bootstrap` (identical to the local warehouse):

| mart | n |
|---|---|
| fct_daily_price | 1,011,496 |
| dim_date | 1,203 |
| dim_company | 975 |

The bootstrap itself ended with `Done. PASS=36 WARN=3 ERROR=0 SKIP=0 NO-OP=0
TOTAL=39` from dbt, then `Cloud bootstrap succeeded.`

**The latest IHSG date** (where the next daily fetch starts from)

```sql
select max(date) as latest_ihsg_date
from idx_signal.raw.prices
where ticker = 'IHSG'
```

Real output after the first scheduled run (2026-12-08):

| latest_ihsg_date |
|---|
| 2026-12-07 |

That scheduled run started at 07:15 WIB, before the market opened, so it found
no new trading data, loaded nothing and skipped dbt. The newest rows come from
the manual run on 2026-12-07. The next run with data starts its window the day
after this date (2026-12-08).

**Stocks fully reloaded in the latest run**

```sql
select ticker, load_date, count(*) as rows_loaded
from idx_signal.raw.prices
where load_kind = 'full'
  and load_date = (select max(load_date) from idx_signal.raw.prices)
group by ticker, load_date
order by ticker
```

Real output after the first scheduled run (2026-12-08); as above, the latest
`load_date` is the manual run of 2026-12-07 (11 rows in total):

| ticker | load_date | rows_loaded |
|---|---|---|
| ASGR | 2026-12-07 | 1,204 |
| BAIK | 2026-12-07 | 668 |
| BBCA | 2026-12-07 | 1,204 |
| BFIN | 2026-12-07 | 1,204 |
| BOBA | 2026-12-07 | 1,204 |
| IPCC | 2026-12-07 | 1,204 |
| JTPE | 2026-12-07 | 1,204 |
| MLBI | 2026-12-07 | 1,204 |
| PSGO | 2026-12-07 | 1,204 |
| VAST | 2026-12-07 | 910 |
| VICI | 2026-12-07 | 1,204 |

Only 11 of about 900 tickers were fully reloaded; the rest got the small daily
window. A ticker is fully reloaded when it is new, or when it had a corporate
action (split or dividend) in the window, because Yahoo then restates its whole
adjusted history. BAIK and VAST have fewer than 1,204 rows because their price
history on Yahoo is shorter.

## Interview questions

1. **Why does the daily job fetch only a 10-day window, and what if it was down
   for two weeks?** Fetching ten years daily would be slow and impolite to
   Yahoo. The window is wider than a long weekend plus a missed run. After a
   longer outage the job asks MotherDuck for the newest IHSG date (`since`) and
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
   same result as one run. Each cloud load is one transaction that deletes the
   day's rows and inserts them again, so the day is replaced, not appended;
   local files are overwritten
   per `load_date`; staging keeps the newest load for each date.

5. **How do you tell a holiday from Yahoo blocking you?** If IHSG has rows in the
   window but none newer than what is loaded (a padded zero-volume repeat does
   not count), it is a holiday: succeed with no new data. If IHSG has no rows in the
   whole window, raise `FetchLooksBlocked` too.
   If IHSG has a row but at least half the recently active stocks do not, raise
   `FetchLooksBlocked`, which fails the run so nothing half-empty is loaded.

6. **Why GitHub Actions cron instead of a Dagster schedule?** A Dagster schedule
   needs an always-on daemon, which costs money for a job that takes minutes a
   day. GitHub starts a fresh machine, runs the job and throws it away, free
   within the monthly allowance. Cost: cron can start many hours late (the code
   works for "the last evening", not for the calendar date) and
   inactive repositories can have schedules paused.

7. **How does the pipeline authenticate to MotherDuck, and where could it be
   safer?** One access token in the `MOTHERDUCK_TOKEN` environment variable,
   passed in the connection config (never in a path or a log). In Actions it is
   an encrypted repository secret visible to one step; on a laptop it sits in
   the Keychain. Safer: a token with a short life or narrower scope, if the
   service offers one, rotated on a schedule.

8. **Why MotherDuck instead of BigQuery?** BigQuery needs a billing account
   (a card) and its no-card sandbox expires tables after 60 days. MotherDuck's
   free plan needs no card and (per its pricing page) throttles instead of
   billing, and because it is
   DuckDB the project keeps one SQL dialect and one dbt adapter with two
   targets.

9. **How did you keep cost and blast radius small?** The account has no card,
   so it cannot be charged; workflows have timeouts and read-only repository
   tokens; the MotherDuck token is exposed to a single workflow step; and the
   token can be revoked in one click. Be honest about the limit: once the runner
   has loaded days, those raw rows exist only in MotherDuck, so a lost account
   would cost data. A pull-back command (cloud to local Parquet) is a possible
   later addition.
