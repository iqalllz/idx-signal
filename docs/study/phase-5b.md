# Phase 5b study guide: the phone dashboard

Written for you, the owner, to read before an interview. Jargon is explained
the first time it appears. Everything here was checked against the code as of
the dashboard redesign (10 Dec 2026); the file names tell you where to look. Only aggregate
numbers appear here, never per-stock results or signals: the repo may go
public, and signals live only in the private group, the warehouse and the
private app. The one ticker that appears (`BBCA`) is the illustrative link
already used in the setup guide.

## What we built

The Telegram digest says what fired. The dashboard lets you, and a few invited
friends, tap a digest line on a phone and see why that signal might deserve
trust: why it fired, what the rule does next, every past trade of that rule on
that stock (out-of-sample = on data the strategy was not tuned on), whether the
pair qualified, and how live signals are doing against what was promised. The sentence to be able to say: "a private phone app that only
reads, through a share that cannot be written to, and that checks the live
record against what friends were actually told."

- **A private Streamlit app** (`dashboard/`) on Streamlit Community Cloud,
  viewers invited by email.
- **Four pages:** Today, Stock, Live vs backtest, Strategies, redesigned once
  after the first version ("The redesign" below says why).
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

What it cannot do: it changes nothing (no notes, watchlists or alerts), decides
nothing (fills, fees, returns and qualification all come from the pipeline), and
shows no business profiles yet (phase 6). It does *derive* a few facts for
display from tables that already exist: why a signal fired, the typical trade,
and the average without the best trade.

## The redesign: what the first version hid

The first version was correct but hard to learn from. It quoted each pair's
**mean** past return, as the digest does. Looking at the backtest behind it (up to
4 Dec 2026), of the 211 pairs that may signal:

- **143 have a losing typical trade.** The *typical* trade is the median: line up
  all trades from worst to best and take the middle one. A mean can be positive
  while most trades lose, if a few wins are very large.
- **103 have no profit left without their single best trade.** One lucky trade
  carries the whole record.

A reader who sees only "mean +7.0%" expects to gain about 7%. So the redesign
draws **every past trade as a dot**, prints the typical result next to the
average, and warns when one trade carries the record. The other changes follow
from the same question, "what does someone need to understand this signal?":

| Page | Before | Now |
|---|---|---|
| Today | Near-identical grey lines; a trade that closed vanished | A card per signal: why it fired, the dots, a warning; days left for held positions; finished trades |
| Stock | No volume on the chart, though nearly every live pair uses a volume rule; a year of candles too thin for a phone; dragging the chart blocked scrolling | A box with why, buy, exit and size; a volume panel; range buttons that refit the price axis; plain yes/no checks; search always there |
| Live vs backtest | A table of "n/a" until trades close | "Too early to say", when the first result is due, what became of each signal; promised against live once trades close |
| Strategies | Definitions, then text | Each rule drawn against the range that luck alone gives |

The design is in `docs/superpowers/specs/2026-12-10-dashboard-redesign-design.md`.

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

The entry point Community Cloud runs. It draws the menu and runs the page the
address asks for.

- **Fixed addresses:** four pages with the paths `today`, `stock`, `live` and
  `strategies`, so a link like `/stock?ticker=BBCA` is stable. Streamlit serves
  its default page at `/` and *ignores that page's path*, so `/today` used to open
  with a "Page not found" box. Now a hidden default page at `/` runs the same
  script as `/today`.
- **Our own menu:** four `st.page_link`s in a row. Streamlit's built-in menu folds
  away behind an icon on a phone, where nobody finds it.
- **Width:** the layout is "wide", inside a centred container of at most 1080
  pixels. A phone uses its full width; a monitor does not stretch the text.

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
  `marts.fct_signal`. `signal_prices` and `past_returns` fetch, in one query each,
  what all of that day's cards need, so a busy day costs no more than a quiet one.
- `recent_results` and `signal_counts`: what became of the signals. Both leave out
  entries the liquidity estimate rejected (`WAS_SENT`): those were never in a
  digest, so they must not appear as signals here.
- `index_move`: the newest IHSG close **that exists**. The newest index row can have
  no close for some hours, so rows without one are skipped and the page names the
  date it shows.
- `live_vs_backtest`: the honesty query (below).
- `prices`: daily bars **as traded**, not split-adjusted, because the markers sit
  at real fill prices.
- `pair_stats`: per strategy for one stock, with the qualification verdict in
  words (too few trades, mean at or below zero, strategy not profitable overall).
- `strategy_summary`, `fold_params`, `coverage`, `runs_consistent`: the Strategies
  page. `strategy_summary` also gives the median, the win rate and the
  luck range (fewest and most qualifying stocks over the random repeats). It counts
  qualifying pairs by the **pair rule**
  (`pair_qualified`), because that is what the chance baseline counts, and
  the pairs that may signal separately. `runs_consistent` checks that
  `backtest.runs` holds the run the marts were built from; if not (say,
  mid-update) the page warns instead of mixing two runs.
- Missing tables return empty frames, so a fresh share does not crash a page.

### `dashboard/rules.py` (the strategies in words)

`why()` says what made a rule fire, with the measured number for the two rules that
send signals ("Volume was 4.2 times its 20-day average"); `exit_rule()` says when it
sells; `max_days()` how long it holds at most.

These are **copies** of what the strategy classes in the pipeline know. Importing
those would pull dbt and Dagster into the cloud install. Copies can drift apart, so
`test_rules.py` compares them with the real classes: the exit sentence and holding
time for every one of the 60 parameter sets, and the two measured numbers day by day
on made-up prices: `volume_ratio` is above the threshold, on an up day, *exactly* on
the days the real rule fires. If a later price correction means the numbers no longer
show the event, `why()` states the condition without a number.

### `dashboard/records.py` (arithmetic on past trades)

`summarise()` turns a list of returns into trades, wins, typical (median), average,
worst, and the average without the best trade. `luck_verdict()` places a count of
qualifying stocks above, inside or below the luck range; a count on the edge is
"inside", because luck did reach it.

### `dashboard/drawings.py` (small drawings)

The dots (`dot_strip`), the luck range (`luck_band`), live against promised
(`promise_gap`) and the progress bar. They are plain HTML boxes placed with CSS:

- **Not Plotly:** Today shows one drawing per signal, and a dozen Plotly charts make
  a phone wait.
- **Not SVG:** the first try was SVG and every test passed, but nothing appeared in
  the browser. `st.html` keeps plain HTML only and silently drops the rest. A test
  now checks that only `div` and `span` are used.
- **One set of colours for light and dark.** Streamlit cannot say reliably which theme
  is on when a page first loads. The green, red and blue were chosen with a checker:
  at least 3:1 contrast on both backgrounds, and distinct for common colour
  blindness. Colour is also never the only sign: losses lie left of the zero line and
  wins right of it.
- **A fixed scale** from -40% to +60%, so two stocks can be compared by eye. Trades
  beyond it are drawn at the edge, which the scale says ("+60% or more").

### `dashboard/charts.py` (the one Plotly chart)

`price_chart` draws the price in grey with trades on top and volume underneath.

- **A trade is one line from buy to sell:** green won, red lost, blue is live. The
  slope says the same as the colour.
- **Candles up to 6 months, a line beyond.** A year of candles is thinner than a
  phone's pixels.
- **Only the chosen range is drawn**, so the price axis always fits it. The range
  buttons are Streamlit controls; the whole history is cached, so switching costs no
  query.
- **The chart does not react to dragging.** A chart that pans on touch traps the
  finger, and the page cannot be scrolled past it.
- **Trades the backtest never closed are left out.** The backtest values a position
  that is still open on its last day (`open_at_end`) and gives it that day as exit
  date. Drawn, it would look like a sale that never happened.

### `dashboard/common.py`

The disclaimer, the footer ("Data up to Mon 8 Dec 2026"), and small formatters
(`pct`, `money`, `record_text`, `is_missing`). `is_missing` exists because pandas turns a
SQL NULL into `None`, `NaN` or `pd.NA` depending on the column type, and a
formatter must treat all three the same. `DISCLAIMER` is **copied** from
`signals/digest.py` rather than imported, because importing the package would
pull dbt and Dagster into the cloud install; a test asserts the two strings are
equal.

### `dashboard/pages/`

- **Today:** the IHSG, three counts, then new entries, exits, held positions and
  what finished in the last two weeks. A card says why the signal fired, draws the
  record, and warns when one trade carries it. Signals keep the digest's order (by
  ticker) and are **never ranked**: a ranking would read as advice. Held positions
  are sorted by days left, and long lists are folded. The page says so when a digest
  went out late, when the IHSG is not in yet, or when prices are newer than the
  digest.
- **The dots can differ from the digest.** The digest quoted the record of its own
  snapshot; the dots come from the latest monthly backtest. When they differ, the
  card also prints what the digest quoted.
- **Stock:** `?ticker=` selects a stock and `&strategy=` a rule; without a rule the
  page picks the one with the newest live signal. The search and rule boxes only
  change the address, and the address decides what is shown, so the browser's Back
  button and copied links work. The box on top explains the newest signal; below
  are the chart, the past trades, and five yes/no checks. The first three decide
  whether the pair may signal. The other two ("still positive without its best
  trade", "made more than holding the stock") change nothing in the pipeline; they
  are there to make the reader think.
- **Live vs backtest:** the honesty check, below.
- **Strategies:** one card per rule. The grey band is the **luck range**: the same
  trades, with the same holding lengths, placed on random entry dates, 20 times, from
  the fewest to the most stocks that qualified that way. The blue dot is the real
  count. Both sides use the same pair rule (at least 15 trades and a mean above 0), as
  in phase 4's report. Each card also shows the **average per year**, because one
  pooled average can hide that the profit came from a single year. Below the cards,
  "Does a good record carry over?" tests how signals are picked (next section).
  Settings per year and the survivorship warning follow. Before
  the first monthly backtest the page says "No backtest results yet."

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

- **One column on a phone**, two on a desktop. Cards are placed row by row, so their
  order stays right when the columns end up under each other.
- **Big tappable `page_link` rows**, with labels of at most 44 characters: Streamlit
  cuts longer ones off at the edge of a phone.
- **Deep links** with the stock and strategy in the URL, and the URL kept in step
  with the choices, so a copied link opens the same view.
- **The page always scrolls:** the chart ignores dragging; a tap shows details.
- **The menu is always visible** instead of folded behind an icon.
- **Warm-load target:** about 3 seconds once the cache is warm.
- **Every signal carries its record and the disclaimer**, even on a narrow
  screen: the record sits in the card or under the link, and the disclaimer is in
  the shared footer.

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
  so next to the numbers. With none at all it says "Too early to say" and when the
  first held position must be sold. The threshold is a judgement call, stated on the page
  (`LIVE_MIN_TRADES`).

What the page cannot tell you: with a few months of live record the gap between
live and quoted is mostly noise. It is the first out-of-sample evidence there is,
and it needs time.

## Does a good record carry over?

Signals go to stocks where a rule did well before. That only makes sense if a good
record says something about the future, so the Strategies page tests it
(`queries.record_check`):

1. For each year, judge every stock on the trades that were **already sold before
   1 January**. At least 5 trades; a good record is a mean above zero.
2. Compare the trades both groups made **in that year**.
3. Count a year only if both groups made at least 30 trades.

The judgement never sees the year it is tested on. On the data up to 4 Dec 2026:

| Rule | Made money in | Good record did better in |
|---|---|---|
| Volume spike | 1 of 4 years | 1 of 3 years |
| Breakout | 2 of 4 | 2 of 2 |
| Band bounce | 3 of 4 | 2 of 2 |
| Oversold bounce | 4 of 4 | too few trades to tell |
| Trend cross | 2 of 4 | 0 of 1 |

What this says, and does not say:

- **The rule behind nearly all signals is the least steady one.** Volume spike earned
  +7.6% per trade in 2025 and lost in the other three years.
- **The qualification rule favours busy rules.** It needs 15 trades on one stock. The
  volume rule fires often enough; Oversold bounce made money every year but never
  reaches 15 on any stock, so it sends nothing.
- **It is a rough check.** Two or three years is very little, trades in the same weeks
  move together, and the answer depends on the minimum: at 15 earlier trades instead
  of 5, the good group wins 2025 for volume spike. And missing delisted stocks flatter
  rules that buy after a fall, so Oversold bounce is not proven either.

The check changes nothing in the pipeline. It is the argument for revisiting the
qualification rule, as a change of its own with the pass mark written down first.

## Testing with AppTest

`tests/dashboard/` has five kinds of test, none of which needs a token or the
network:

- **Queries** (`test_queries.py`) run against a small DuckDB file built from
  hand-written fixtures and check columns and rows, including NULL handling,
  the like-for-like quoted figures and missing backtest tables.
- **Charts and drawings** (`test_charts.py`, `test_drawings.py`) check that the right
  marks are in the right places.
- **Rules and records** (`test_rules.py`, `test_records.py`): the copies against the
  real strategies, and the arithmetic against numbers worked out by hand.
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

What AppTest does not cover: how the page **looks** (the vanished SVG passed every
test), real MotherDuck access, the real login and Telegram's in-app browser. The
first needs eyes: after a change, look at each page at phone and desktop width, in
light and dark. The rest are the owner checkpoint and the phone checklist in the
setup guide.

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
- **Some price histories have holes Yahoo does not explain.** In the local data up to
  4 Dec 2026, 15 stocks have a one-day fall of more than 40%, more than IDX's normal
  daily limits allow, probably an unrecorded split. 8 backtest trades span such a day. The
  chart shows the jump as it is in the data.
- **The sentences in `rules.py` are copies** of the pipeline's rules. A test keeps them
  equal, but a new strategy needs an entry there (until then it shows its code name).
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
No. The strategies page draws the phase 4 finding: only one rule qualifies on more
stocks than random dates would, and its typical trade still loses. Also, the pairs that may signal come from a survivorship-biased four-year
window. The live page is the first real out-of-sample evidence and needs months.
Every signal is shown with its record and the disclaimer for that reason.

**10. Why read live data instead of exporting a file?**
A live read through the share is one moving part and as fresh as the last run
(within about 5 minutes of the evening job, then up to 15 minutes for the app to
notice the new day). An export
would need a second pipeline and a private place to host the file. The trade-off
is that the app depends on MotherDuck being reachable and on the shared compute
budget, which is why the cache exists.

**11. Why show the median next to the mean?**
Because the mean hid the risk. Of the 211 pairs that may signal, 143 have a median
trade that loses, and 103 have no profit left without their best trade. A few large
wins lift the mean. Someone who follows three signals will probably not catch one of
those wins, so the typical trade describes their experience better. I draw every
trade as a dot, so the reader sees the shape and not only two numbers.

**12. The rule texts are duplicated in the dashboard. Isn't that bad practice?**
It is a trade. Importing the pipeline package would install dbt and Dagster in the
cloud app. Instead the copies are small, and a test compares them with the real
classes for every parameter set, and checks the "why" numbers against the days the
real rule fires. A change on one side fails the build.

**13. What did the tests miss?**
The first drawings were SVG. All tests passed and the page showed nothing, because
Streamlit strips SVG from HTML. AppTest sees what the app sends, not what the browser
keeps. I found it by looking at the page, switched to plain HTML, and added a test
that allows only the tags that survive.

**14. Did you test whether your own selection rule works?**
Yes, and it is weak. I judged each stock on trades finished before a year began and
compared the good and the poor group in that year. For the volume rule, which sends
nearly all signals, the good group did better in only 1 of 3 years, and the rule
itself made money in 1 of 4. I put that on the dashboard instead of hiding it. The
sample is small and the result shifts with the minimum number of trades, so I call it
a reason to redesign the rule, not proof.
