# Phase 5b study guide: the phone dashboard

Written for you, the owner, to read before an interview. Jargon is explained
the first time it appears. Everything here was checked against the code as of
the Phase 5b commits; the file names tell you where to look. Only aggregate
numbers appear here, never per-stock results or signals: the repo may go
public, and signals live only in the private group, the warehouse and the
private app. The one ticker that appears (`BBCA`) is the illustrative link
already used in the setup guide.

## What we built

The Telegram digest says what fired. The dashboard lets you, and a few invited
friends, tap a digest line on a phone and see why that signal might deserve
trust: the stock's chart with past backtest trades marked, the pair's
out-of-sample record (out-of-sample = tested on data the strategy was not tuned
on), whether the pair qualified, and how live signals are doing against what
was promised. The sentence to be able to say: "a private phone app that only
reads, through a share that cannot be written to, and that checks the live
record against what friends were actually told."

- **A private Streamlit app** (`dashboard/`) on Streamlit Community Cloud,
  viewers invited by email.
- **Four pages:** Today, Stock, Live vs backtest, Strategies.
- **A read-only way in:** a restricted MotherDuck share of `idx_signal`, granted
  to a service account (`idx_dashboard`) whose token is the app's only
  credential.
- **Deep links:** each entry and exit line of a new digest ends with a `chart`
  link to `<DASHBOARD_URL>/stock?ticker=XXXX&strategy=...`.
- **Two CLI commands** to set up and prove the access: `idx dashboard-share`
  and `idx dashboard-check`.

The data flow:

```
daily.yml: idx daily -> MotherDuck idx_signal ----> restricted share (updates itself, ~5 min)
                         marts.*, signals.*, backtest.*              |
                                                                     | ATTACH as `idx`, read-only
 Telegram digest line --chart link--> Streamlit app (private) <------+
   (DASHBOARD_URL variable)          data.py: one connection, queries cached 6 h
                                     queries.py -> pages/*.py (+ charts.py)
```

What it cannot do: it changes nothing (no notes, watchlists or alerts), computes
nothing new (it reads marts and backtest tables that already exist), and shows
no business profiles yet (phase 6).

## What the owner checkpoint found

Between building the access code and the pages, you ran the real setup. The
findings are facts about MotherDuck's free plan and are why the design looks as
it does:

- **Lite has no read-only "read scaling" instances.** The plan was a read-only
  share read by a service account. A **Read Scaling** token for that account
  could not attach the share (`PermissionException`); a **Read/Write** token for
  the service account works. That is acceptable because the account has only
  read rights on the share, and `idx dashboard-check` proves writes to the share
  are refused.
- **Your organisation was still on the Business trial** at the time. Re-run
  `idx dashboard-check` after the trial ends and the organisation is on Lite.
- **MotherDuck remembers the shares an account attached.** A second `ATTACH`
  fails with "already attached". The app and the check therefore reuse `idx`
  only if `duckdb_databases().path` names our share
  (`_share/idx_signal_dashboard/<id>`, the URL without its `md:`), and refuse
  any other database under that name.
- **The grant vanished once**, probably when tokens or accounts changed.
  Re-running `idx dashboard-share` restores it.
- **Deep links survive the private-app login on a phone:** `/stock?ticker=BBCA`
  landed on the Stock page after signing in. No fallback was needed.
- **The page shows which connection step failed** (the step name and the error's
  class name only), so setup mistakes are fixable without leaking a token or the
  share URL. The setup guide's Troubleshooting says what each step name means.
- **Streamlit Community Cloud installs `dashboard/requirements.txt`**, the file
  next to the entry point, not the root `uv.lock`.

A side finding, outside 5b: GitHub's scheduler once delayed the daily run by
about 11 hours, so one day was not loaded when the next run started and the
freshness alert from 5a would have fired. It is tracked as separate work.

## Walk the code

### `dashboard_access.py` and the two CLI commands (in `src/idx_signal/`)

This is the only part of 5b that lives in the pipeline package, because it runs
on your laptop with the owner token, not in the app.

- `create_share` runs `CREATE SHARE ... ACCESS RESTRICTED VISIBILITY HIDDEN
  UPDATE AUTOMATIC` and `GRANT READ ON SHARE ... TO <service account>`.
  *Restricted* = only granted users can attach it; *hidden* = not listed;
  *automatic* = new data appears within about 5 minutes of a write, so nobody
  re-shares after the daily job. Running it twice is safe. The service-account
  name is checked against a plain-characters pattern because `GRANT` cannot
  take a parameter.
- `check_access` attaches the share as the app's identity and proves three
  things: it can read (latest price date and latest digest date), the token
  cannot see `idx_signal` itself, and a write is refused. The account check
  asks `duckdb_databases()` whether a database named `idx_signal` is visible:
  the owner's account has it, the service account has only the share. It runs
  before the write probe because, with the owner's token, the share is
  read-only too, so the probe alone would pass and hide a token that can
  write to the real database. The write probe is a `CREATE TABLE` on the
  share; the command exits with an error unless reading works, the token is
  not the owner's and the write is blocked. Any problem is printed as one
  `Problem: ...` line naming the stage (attaching, reading, the account, the
  probe). That is the evidence for "the dashboard can never damage the data",
  rather than a promise.
- Errors carry fixed text and the exception class name only; the token goes in
  the connection config, never in a string that could be printed.

### `dashboard/app.py`

The entry point Community Cloud runs. `st.set_page_config(layout="centered")`
(a single narrow column) and `st.navigation` with four pages, each with a short
URL path (`today`, `stock`, `live`, `strategies`) so a link like
`/stock?ticker=BBCA` is stable.

### `dashboard/data.py` (the connection and the cache)

- **Two modes**, chosen by the environment. With `IDX_DASHBOARD_DB` set, the app
  opens that DuckDB file read-only (local preview, no token). Otherwise it
  signs in to MotherDuck and attaches the share. Both modes end with the data
  attached as `idx`, so every query says `idx.marts.<table>` and works
  unchanged.
- **`connect()`** is `st.cache_resource`: one connection per app process, shared
  by all sessions. Each query call takes a **cursor** from it (a DuckDB
  connection is not safe to share between threads; cursors made from it are,
  and Streamlit runs sessions in separate threads).
- **`run(query_fn, *args)`** wraps `st.cache_data` with a 6-hour time to live
  and at most 200 entries. The cache key is the query function's name, its
  arguments and the **data version** (the function itself and the cursor are
  not hashed), so query names must be unique. The data version is the newest
  trading day, read by one tiny cached query that expires every 15 minutes.
  When the evening job adds a day, the version changes and every query misses
  the cache at once, so pages refresh together. One gap remains: prices are
  written a few minutes before the digest and `fct_signal`, so a visit in
  that window can cache the previous digest under the new day for up to 6
  hours. The cursor is closed after each call.
- **Query errors:** if a query fails after connecting (MotherDuck busy, a
  table being replaced), `run` shows "Cannot load this data right now
  (<ErrorClass>)." and stops the page. `dashboard/app.py` sets
  `client.showErrorDetails = "type"` in code (Community Cloud may not read a
  config file in a subfolder; copies of `.streamlit/config.toml` sit at the
  repo root and next to the app as well), so any other unexpected error also shows
  only its type, never a message that could hold the share URL. Streamlit
  reads that file from the folder next to the entry point.
- **Step-named errors:** `CloudConnectError(step, error)` records which of six
  steps failed (reading secrets, checking `share_url`, signing in, checking the
  account, attaching the share, checking the attached share) and the error's
  class name. The page shows those two words; the driver's text, which can hold
  the share URL, is never shown.
- **Checking the account:** right after signing in, the app refuses to go on
  if the token can see the owner's database `idx_signal` (a `SELECT` on
  `duckdb_databases()`): the owner's token pasted by mistake would let a leak
  write to the real data.
- **`share_url` is validated** (must start with `md:_share/`, no quote) because
  an `ATTACH` target goes into SQL text, which cannot take parameters.

### `dashboard/queries.py` (all SQL, no Streamlit)

Plain functions `(cursor, ...) -> DataFrame`, so tests run them against a local
DuckDB file. They select only the columns a page needs and filter by ticker
where they can (the Stock page never loads all stocks' prices). Highlights:

- `today_rows`: the latest digest's entries, exits and open positions from
  `marts.fct_signal`.
- `live_vs_backtest`: the honesty query (below).
- `prices`: daily bars **as traded**, not split-adjusted, because the markers sit
  at real fill prices.
- `pair_stats`: per strategy for one stock, with the qualification verdict in
  words (too few trades, mean at or below zero, strategy not profitable overall).
- `strategy_summary`, `fold_params`, `coverage`, `runs_consistent`: the Strategies
  page. `strategy_summary` counts qualifying pairs by the **pair rule**
  (`pair_qualified`), because that is what the chance baseline counts, and
  the pairs that may signal separately. `runs_consistent` checks that
  `backtest.runs` holds the run the marts were built from; if not (say,
  mid-update) the page warns instead of mixing two runs.
- Missing tables return empty frames, so a fresh share does not crash a page.

### `dashboard/charts.py` (Plotly, no Streamlit)

- `price_chart`: candlesticks plus entry/exit markers for out-of-sample backtest
  trades and live signals. Green = won, red = lost, grey = still open; backtest
  markers have a white outline, live ones a dark outline. There is no legend
  (up to 12 entries would fill a phone screen); the caption under the chart
  explains the markers, and tapping one names it ("Backtest entry").
- `live_vs_backtest_chart`: grouped bars, live mean against quoted mean.
- `_fit_y`: the chart opens on the last 12 months with the y-axis fitted to that
  window plus about 5% padding. The 3M / 1Y / All buttons change the x range
  only; they do not rescale y. We accepted this for phones: buttons that rescale
  y need extra Plotly machinery, and the fitted opening view is the one nearly
  everyone sees.
- `CHART_CONFIG` hides the hover toolbar (hard to tap on a phone) and keeps
  scroll and touch zoom.

### `dashboard/common.py`

The disclaimer, the footer ("Data up to Mon 8 Dec 2026"), and small formatters
(`pct`, `record_text`, `is_missing`). `is_missing` exists because pandas turns a
SQL NULL into `None`, `NaN` or `pd.NA` depending on the column type, and a
formatter must treat all three the same. `DISCLAIMER` is **copied** from
`signals/digest.py` rather than imported, because importing the package would
pull dbt and Dagster into the cloud install; a test asserts the two strings are
equal.

### `dashboard/pages/`

- **Today:** the latest digest day, then three sections (new entries, exits, open
  positions). Each row is one `st.page_link` (a big tappable button that carries
  `ticker` and `strategy` as query parameters) plus one caption line: liquidity,
  days held and return so far *before fees*, and the pair's out-of-sample record.
- **Stock:** `?ticker=` selects a stock; without a known one it shows a search
  box (ticker and company name), and the choice is written back into the URL so
  the page stays shareable. Header flags (special monitoring, delisted, board
  history unknown), the chart, the out-of-sample record per strategy with a
  **Qualified / Not qualified: reason** label, and the stock's live signals.
- **Live vs backtest:** the honesty check, below.
- **Strategies:** the phase 4 report on a phone: pooled out-of-sample mean per
  strategy, pairs tested, **qualifying pairs versus how many qualify by
  chance** (the chance baseline: the same trades, with the same holding
  lengths, placed on random entry dates, 20 repeats), then a separate **May
  signal** line (qualifying pairs of a strategy that is also profitable
  overall; "0 (strategy not profitable overall)" otherwise), the parameter set
  chosen each year and the live one, grid sizes, and the survivorship warning.
  Both sides of "versus chance" use the same pair rule (at least 15 trades and
  a mean above 0), as in phase 4's report; comparing may-signal pairs with
  chance would set a stricter count against a looser one. Before the first
  monthly backtest the page says "No backtest results yet."

### The digest link (`src/idx_signal/signals/digest.py`, `daily.yml`)

`build_digest` takes an optional `dashboard_url`. With it, the first line of each
entry and exit gets a `chart` link; without it the text is exactly 5a's. The
URL is a repository **variable** (`DASHBOARD_URL`), not a secret: it is useless
without an invited login. The link is Telegram HTML, so the address and the
parameters are escaped. Already-sent digests are not rewritten, and `--resend`
sends the stored text as it was.

## Why live reads, a share and a service account

| Choice | Alternative | Why this one |
|---|---|---|
| Read MotherDuck live, cache 6 h | The daily job exports a file the app reads | One pipeline, always as fresh as the last run; no second file host to run |
| Restricted share + service account | Your normal read/write token in Streamlit | MotherDuck holds the only copy of the cloud price days; a leaked app token must not be able to change it |
| Restricted share + service account | A read-scaling token | Not available on the free Lite plan (the checkpoint found it also cannot attach a share) |
| Restricted + `GRANT` | An unrestricted link-style share to another account | Anyone with the link could attach an unrestricted share |
| Read/Write token on a read-only grant | Nothing better on Lite | The grant is what limits it; `dashboard-check` proves writes fail |

The security argument, in one breath: the token in Streamlit belongs to an
account with *read-only rights on one share*. Even with the token, an attacker
can read the same data the viewers see and can change nothing; the share is a
read-only, zero-copy view, so the real database is not reachable. The honest caveat is
that the token type is Read/Write, so the guarantee rests on the grant, which is
why the check is a command you can re-run (and should after the Business trial
ends).

## Why a separate `requirements.txt`

Streamlit Community Cloud installs the requirements file next to the entry
point, so `dashboard/requirements.txt` is what is installed, not the root
`uv.lock` (dbt, Dagster and the scrapers would make the build slow and fragile).
It pins only Streamlit, DuckDB, pandas and Plotly, at the versions in the lock
file. The same libraries are in the repo's **dev** group so CI can test the app;
the package's runtime dependencies are unchanged. The price: the pins live in two
places, so a version bump must touch both.

## Caching and the free compute budget

- **Caching:** each query result is cached for **6 hours** (the data changes once
  per evening, so a longer cache would show stale data and a shorter one costs
  compute), and every cache key includes the newest trading day, re-read every
  15 minutes with one tiny query. A new day therefore refreshes all pages
  together within about 15 minutes. One connection serves the whole process.
- **Budget:** the free Lite plan gives the whole organisation 10 compute-unit
  hours of "Pulse" compute per month (MotherDuck's pricing page,
  https://motherduck.com/product/pricing/; limits change, so check it). That
  budget is shared by the daily job, the monthly backtest and the dashboard. With
  the 6-hour cache, a few viewers a day mean a handful of queries per cache
  window, not one per tap. The setup guide asks you to note the usage screen
  before and after a week of normal use; share the difference before inviting
  more people.
- **Idle apps sleep.** Community Cloud puts an unused app to sleep; the first
  visit shows a wake-up button and takes about a minute. That is the hosting
  tier, not a bug.

## Phone-first choices

Most viewers arrive from a Telegram digest on a phone, so:

- **One narrow column** (`layout="centered"`), short tables, big tappable
  `page_link` rows instead of inline text links.
- **Percent columns shown as percentage points** with a printf format
  (`+2.0%`), which is shorter than a fraction with many decimals.
- **Deep links** with the stock and strategy in the URL, and the URL kept in step
  with the choices, so a copied link opens the same view.
- **Touch charts:** pan and zoom by touch, no toolbar, a fixed y-range
  fitted to the last 12 months. No legend: with backtest and live, entries and
  exits and three outcomes it would have up to 12 entries, so a caption under
  the chart explains the markers instead.
- **Warm-load target:** about 3 seconds once the cache is warm.
- **Every signal carries its record and the disclaimer**, even on a narrow
  screen: the record sits on the line under the link, and the disclaimer is in the
  shared footer.

## How Live vs backtest compares with what the digest quoted

The honesty check compares live results with what friends were actually told,
not with the latest backtest.

- **Live** = closed live trades only (status `closed`), win rate and mean net
  return, after fees. Positions still held are only counted ("Open").
- **Quoted** = the out-of-sample mean the digest printed when each of those
  signals was sent. Each `fct_signal` row keeps a copy of that record (from the
  snapshot in force that day), so the page takes the **plain average of those
  copies over the same closed rows**: each live trade counts once on both
  sides, so the two means answer the same question ("per live trade, what was
  promised and what happened"). Weighting by the backtest trade count would
  instead let one pair with a long backtest dominate the promise while it
  counts once in the live mean. Each quoted figure skips rows where it is
  missing, so one missing value cannot distort the others.
- **Why not the latest backtest:** it is rewritten every month, so comparing live
  results with it would let the yardstick move. The page measures a promise made
  on a given day against what happened.
- **Too few to judge:** below 10 closed live trades per strategy the page says
  so next to the numbers. The threshold is a judgement call, stated on the page
  (`LIVE_MIN_TRADES`).

What the page cannot tell you: with a few months of live record the gap between
live and quoted is mostly noise. It is the first out-of-sample evidence there is,
and it needs time.

## Testing with AppTest

`tests/dashboard/` has four kinds of test, none of which needs a token or the
network:

- **Queries** (`test_queries.py`) run against a small DuckDB file built from
  hand-written fixtures and check columns and rows, including NULL handling,
  the like-for-like quoted figures and missing backtest tables.
- **Charts** (`test_charts.py`) check each figure's traces and marker counts.
- **Pages** (`test_pages.py`) use Streamlit's **AppTest**, a harness that runs a
  page script headlessly and exposes its elements. Each page renders without
  exceptions with the disclaimer present; the Stock page opened with `ticker`
  in the query parameters shows that stock; an unknown ticker shows a friendly
  message. AppTest cannot click links, so tests set the query parameters
  directly, which is exactly what a link does.
- **Guards:** a static check that `dashboard/` contains no write SQL keywords
  and imports nothing from `idx_signal` (both checked by parsing, not by grep),
  a test that the copied disclaimer equals `digest.DISCLAIMER`, and tests that
  an owner token is refused (by the app and by `dashboard-check`) and that a
  failing query shows only its error class.
- The digest link has its own tests: present with a URL, absent without, and
  escaped.

What AppTest does not cover: real MotherDuck access, the real login and
Telegram's in-app browser. Those are the owner checkpoint and the phone
checklist in the setup guide.

## Known limitations (say these before the interviewer does)

- **The read-only guarantee rests on the grant, not the token type**, because Lite
  has no read-only tokens. It was proved on a Business-trial organisation; it must
  be re-proved after the trial (`idx dashboard-check`).
- **The grant can vanish** (it did once); the fix is re-running
  `idx dashboard-share`. The app then shows "attaching the share" as the failed
  step.
- **A new trading day shows within about 20 minutes** of the evening job (about
  5 for the share to update, up to 15 for the app to notice). A change that
  does not add a day, such as the monthly backtest, can take up to 6 hours to
  appear (the Strategies page warns if its tables come from different runs
  meanwhile). "Data up to" in the footer tells the reader which day.
- **The chart's y-range is fixed on first view** and does not follow the 3M / All
  buttons.
- **Compute is shared** with the pipeline; heavy use by many viewers could eat
  the monthly budget.
- **Free hosting sleeps** when idle.
- **Telegram's in-app browser** may block Google sign-in; the setup guide gives
  the fallback (sign in once in Safari or Chrome). Deep links worked after login
  in the test.
- **Survivorship bias and the phase 4 limits carry over**, and the page says so.
- **Not investment advice**, and every page says so.

## Try it

Local preview against your laptop warehouse (needs a token for nothing; it opens
the file read-only, so close other DuckDB sessions first):

```bash
IDX_DASHBOARD_DB=data/warehouse.duckdb uv run streamlit run dashboard/app.py
```

Then open `http://localhost:8501/stock?ticker=BBCA`. Run the tests:

```bash
uv run pytest tests/dashboard -q
```

Prove the cloud access (token from the Keychain, as in the setup guide):

```bash
MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-dashboard-token -w)" \
  uv run idx dashboard-check --share-url '<SHARE_URL>'
```

Expected: `Can read: yes` and `Write blocked: yes`.

## Interview questions

**1. How does the dashboard read the data without being able to damage it?**
It signs in as a separate MotherDuck service account that has read rights on one
restricted share of the database and nothing else. A share is a read-only,
zero-copy view of the data; writes to it are refused, and the real database is
not reachable. The check command attaches the share with the app's token and
proves it can read, cannot see `idx_signal` itself (so it is not the owner's
token) and cannot write, so the claim is evidence, not trust. The app makes the
same account check every time it connects.

**2. Why not a read-scaling token, the standard read-only way?**
The free Lite plan has no read-only read-scaling instances, and in testing a Read
Scaling token could not even attach the share (`PermissionException`). A
Read/Write token on the service account does work, and it is safe because the
account's rights are read-only on the share. The honest cost is that the guarantee
depends on the grant, so I re-run the check after plan changes.

**3. What goes wrong if the grant disappears?**
The app can sign in but not attach the share, and its error page names the failed
step ("attaching the share") and the exception class only, never the driver's text.
Re-running the share command restores the grant. I show the step name because a
generic "cannot reach the data" is unfixable, while the full error could leak the
share URL.

**4. Why does the dashboard have its own requirements file?**
Streamlit Community Cloud installs the file next to the entry point. Using the
repo's lock would install dbt, Dagster and the scrapers, which slows deploys and
adds failure modes for an app that needs four libraries. The cost is pins in two
places.

**5. How do you keep the free tier from running out of compute?**
Queries are cached for 6 hours (the data changes once per evening) and one
connection serves the process, so a few viewers cost a handful of queries per
window, plus one tiny "newest day" query every 15 minutes while someone is
looking. Each query selects only needed columns and filters by ticker. The free
plan's 10 CU-hours per month is shared with the pipeline, so I record the usage
screen before and after a week and look at it before inviting more people.

**6. What does the Live vs backtest page compare, and why that way?**
Closed live trades against the out-of-sample record that was quoted when each
signal was sent, averaged over the same closed trades so each live trade counts
once on both sides: like with like. The latest backtest is
rewritten monthly, so comparing with it would let the yardstick move; this
compares what friends were told on the day with what happened. Below 10 closed
trades it says "too few trades to judge".

**7. How did you test a Streamlit app without a browser?**
Queries and charts are plain functions with no Streamlit in them, tested against a
small DuckDB fixture. Pages run under Streamlit's AppTest, which executes the
script headlessly. It cannot click links, so tests set the query parameters, which
is what a link does. A static check asserts there is no write SQL in the app.

**8. How does a Telegram link reach the right stock page, behind a login?**
Each digest line has a link with `ticker` and `strategy` in the URL, and the app's
pages have fixed URL paths. Streamlit's login redirects back to the requested URL;
on a real phone, after signing in, the stock link landed on the Stock page. The
app also writes the user's choices back into the URL, so copied links reopen the
same view.

**9. Does the dashboard show the signals make money?**
No. The strategies page repeats the phase 4 finding that almost nothing beats
chance, and the pairs that may signal come from a survivorship-biased four-year
window. The live page is the first real out-of-sample evidence and needs months.
Every signal is shown with its record and the disclaimer for that reason.

**10. Why read live data instead of exporting a file?**
A live read through the share is one moving part and as fresh as the last run
(within about 5 minutes of the evening job, then up to 15 minutes for the app to
notice the new day). An export
would need a second pipeline and a private place to host the file. The trade-off
is that the app depends on MotherDuck being reachable and on the shared compute
budget, which is why the cache exists.
