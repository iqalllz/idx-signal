# Phase 5b design: The dashboard

Date: 2026-12-09. Parent spec:
`docs/superpowers/specs/2026-12-06-idx-data-platform-design.md` (sections
"Daily signals", "Users and access", Phases → 5). Builds on
`2026-12-08-phase-4-backtest-design.md` and
`2026-12-08-phase-5a-signals-design.md`. Where this document is silent, those
rule.

*Superseded in part on 2026-12-10 by
`2026-12-10-dashboard-redesign-design.md` (page layouts, chart behaviour, and the
"no new computations" non-goal).*

## Intent

The Telegram digest says *what* fired. The dashboard lets the owner and a few
friends tap a digest line on their phone and see *why they might trust it*:
the stock's chart with past backtest trades marked, the pair's out-of-sample
record, whether it qualified, and how live signals are doing against the
backtest. It is also the CV demo of phase 5 ("a live digest and the
dashboard"), so it must be honest and explainable.

**Demo:** tap a stock in a real digest on a phone → its page opens with the
chart, trades and record; the live-vs-backtest page shows the honesty check.

## Users and how they use it (owner's answer)

- The owner and friends, **mostly on a phone, arriving from the Telegram
  digest**. Laptop use must work but is secondary.
- So: every page is a single narrow column, big touch targets, charts that
  pan/zoom by touch, and **deep links** from each digest line to the
  stock's page.

## Goals

- A private Streamlit app on Streamlit Community Cloud, viewers invited by
  email (owner chose, phase 5a design).
- Four pages: **Today**, **Stock**, **Live vs backtest**, **Strategies**.
- Every listed stock can be looked up (parent spec: every ticker can be
  analysed), with unqualified pairs labelled, not hidden.
- Digest lines link to the stock page.
- The app can **read** the warehouse but can never change it.
- Setup guide `docs/setup/dashboard.md`, study guide `docs/study/phase-5b.md`.

## Non-goals

- Business profiles and driver sensitivity (phase 6; the stock page should
  leave room for a profile section later).
- Any writing from the app: no settings, notes, watchlists, alerts.
- Public access, sign-up, our own login code (Streamlit handles login).
- New computations: the app only reads marts that already exist.

## Anti-goals

- **A signal shown without its track record and the disclaimer.** Every page
  that shows a signal shows the pair's out-of-sample record next to it and
  the fixed disclaimer *"Strategy output based on past data. Not investment
  advice."*
- **In-sample numbers** anywhere. Backtest numbers are out-of-sample only,
  as stored by phase 4.
- **A dashboard that can damage data.** No credential in Streamlit may be
  able to write to `idx_signal`.
- **Hidden small samples.** Live results with few trades carry a visible
  "too few trades to judge" note.
- **Slow on a phone.** A page that takes longer than a few seconds on mobile
  data is a failure even if it is correct.

## Approaches

**Where the data comes from** (owner chose A):
- **A. Read MotherDuck live** with caching (about an hour per query). Simple,
  always as fresh as the last daily run. **Chosen.**
- B. The daily job exports a small file the app reads. No MotherDuck token on
  Streamlit, but a second pipeline and a private file host to maintain.

**How the app is kept read-only** (owner chose 1, after it turned out
MotherDuck's free Lite plan has no read-only "read scaling" tokens):
- **1. A read-only share for a separate app identity.** The owner shares
  `idx_signal` as a MotherDuck share that updates automatically; a second
  MotherDuck identity (a service account in the owner's organisation, or a
  separate free account) attaches only that share; its token goes into
  Streamlit. A leaked token could read the data but never change it.
  **Chosen.**
- 2. The owner's normal read/write token in Streamlit. Rejected: MotherDuck
  holds the only copy of the cloud price days.
- 3. Approach B above.

**Charts:** Plotly (candlesticks, markers for trades, touch pan/zoom).
Alternatives: Altair (no native candlestick), Streamlit's built-in charts
(too limited for trade markers).

## Decisions

### Access (owner steps, builder verifies first)

- A share of `idx_signal` with **automatic updates**, so the app sees each
  evening's data without anyone re-sharing.
- An app identity that can read **only** that share: a MotherDuck **service
  account** in the owner's organisation (Lite includes two), given access
  with a **restricted** share plus `GRANT READ ON SHARE` to that account.
  *(Not a link-style "unrestricted" share to a separate free account: any
  MotherDuck user with the link could attach it.)*
- **The builder verifies this on the real free plan before building on
  it:** that the share can be created, attached by the app identity, sees a
  new row after the daily job writes, and that a write through the app
  token fails. If any step is impossible on Lite, **stop and ask the owner**
  (the alternatives are options 2 and 3 above).
- The app token is stored like the others: Keychain service
  `idx-signal-dashboard-token`, then pasted by the owner into Streamlit's
  secrets screen (Streamlit has no command-line secret upload). Never in the
  repo, never printed.
- In the app, the share is attached under a fixed alias and every query
  names it; the app never runs `CREATE`, `INSERT`, `UPDATE` or `DELETE`.

### Code layout

- `dashboard/` at the repo root, separate from the `idx_signal` package:
  - `app.py`: the entry point Community Cloud runs; page navigation,
    the shared footer (disclaimer, "data as of").
  - `pages/`: one file per page.
  - `queries.py`: all SQL, as plain functions `(con, …) -> DataFrame`, so
    they can be tested against a local DuckDB file without Streamlit.
  - `charts.py`: Plotly figure builders, testable without Streamlit.
  - `data.py`: the connection (cached once per app process) and cached
    query wrappers (about one hour).
  - `requirements.txt`: only what the app needs (Streamlit, DuckDB, pandas,
    Plotly), pinned. Community Cloud picks the requirements file next to
    the entry point, so it does not install dbt or Dagster. *(Builder
    verifies this on a real deploy.)*
- The dashboard does not import `idx_signal` (that would pull the heavy
  dependencies). Where it needs the same constant (the disclaimer), it keeps
  a copy and a test asserts the copy equals `digest.DISCLAIMER`.
- **Local preview** against the laptop warehouse: an environment setting
  points the app at `data/warehouse.duckdb` (opened read-only) instead of
  MotherDuck, so the owner can run `streamlit run dashboard/app.py` without
  any token.
- Streamlit and Plotly are added to the repo's **dev** dependency group so
  tests run in CI; the package's runtime dependencies stay unchanged.

### Pages

All pages: single column, `centered` layout, short tables (few columns,
tap a row or a link to drill in), the disclaimer and "data up to <date>" at
the bottom.

1. **Today** (home)
   - The latest digest's trading day (from `signals.digests`: the app reads
     the marts plus `signals.digests` and the `backtest.*` tables, all
     read-only). Positions are shown as of the latest data, which is that
     day after the evening run.
   - New entries and exits of that day, then open positions: ticker,
     strategy, days held, return so far (before fees), liquidity label, and
     the pair's out-of-sample record (trades, win rate, mean net).
   - Each row links to its stock page.
   - Source: `marts.fct_signal`.
2. **Stock** (`?ticker=XXXX`, optional `&strategy=…`)
   - A search box over all listed stocks (ticker and company name) when no
     ticker is given.
   - Header: company name, board, flags: "special monitoring: never sends
     signals", "delisted", "board history unknown".
   - Price chart: candlesticks on as-traded prices, default last 12 months,
     buttons 3M / 1Y / All. Markers: out-of-sample backtest entries and
     exits (from `fct_backtest_trade`) and live signals (from `fct_signal`),
     colour by win/loss, filterable by strategy.
   - Per strategy for this stock: out-of-sample trades, win rate, mean and
     median net, max drawdown, exposure, buy-and-hold and IHSG over the same
     period, and a clear **qualified / not qualified** label with the
     reason (too few trades, mean ≤ 0, strategy not profitable overall).
   - Live signals for this stock (all statuses), newest first.
3. **Live vs backtest** (the honesty check)
   - Per strategy: live closed trades, win rate and mean net return, next
     to the out-of-sample record **the digest quoted when each signal was
     sent** (the snapshot copy stored on each `fct_signal` row, averaged
     over the same closed live trades so each trade counts once, like the
     live figure next to it), not the latest monthly backtest, which is
     rewritten each month *(Claude's call: the honesty check compares live
     results with what friends were told; the plain average replaced an
     earlier out-of-sample-trade weighting after the final review)*.
   - Open positions count. "Too few trades to judge" below 10 live closed
     trades *(Claude's call: a threshold, stated on the page)*.
   - Source: `fct_signal`, `fct_strategy_performance`.
4. **Strategies** (the phase 4 report on a phone)
   - Per strategy: pooled out-of-sample mean, pairs tested, pairs passing
     the pair test versus pairs passing it by chance (chance baseline, as in
     the phase 4 report), pairs that may signal (pair test and strategy
     profitable overall), the parameter set chosen each year and the live
     one, grid sizes.
   - The survivorship warning (delisted stocks included / without prices).
   - Source: `backtest.*` tables and `fct_strategy_performance`.

### Deep links from the digest

- The dashboard's address is a repository **variable** `DASHBOARD_URL` (not
  a secret: it is useless without an invited login), passed to the signal
  step.
- Each line in "New entries" and "Exits" gets a short link to
  `<DASHBOARD_URL>/stock?ticker=XXXX&strategy=…` (Telegram HTML `<a>`,
  escaped). When `DASHBOARD_URL` is unset the digest is exactly as in 5a.
- Sent digests stay unchanged: links are added only to new digests;
  `--resend` sends the stored text as it was.
- **Spike first** *(found in review)*: nothing documents whether
  `/stock?ticker=…` survives Streamlit's login for a viewer who is not yet
  signed in, or whether Google sign-in works inside Telegram's in-app
  browser. Before building pages, the builder deploys a two-page test app
  privately and tries both on a phone. Acceptable fallbacks, in order: the
  first-ever login lands on Today and later taps go straight to the stock
  page; the setup guide tells viewers to sign in once in their normal
  browser (or the emailed link) and to set Telegram to open links there. If
  neither works, stop and ask the owner.

### Performance

- One cached connection per app process; each query cached about an hour
  (the data changes once a day).
- Queries select only the needed columns and filter by ticker where they can;
  the stock page never loads all stocks' prices.
- Target: a page usable within about 3 seconds on a phone after the cache is
  warm; the first load after the app sleeps may be slower (Community Cloud
  puts idle apps to sleep), which the setup guide explains.
- **Free compute budget** *(found in review)*: MotherDuck Lite gives the whole
  organisation 10 compute-hours a month, shared with the daily job and the
  monthly backtest. The builder measures a page load's cost and the current
  monthly use (MotherDuck's usage screen, read by the owner), and sets the
  cache length so a few viewers a day cost a small share of the budget
  (default: cache until the data can next change, at most 6 hours). The
  setup guide says where to watch usage.

### Testing

- `queries.py` against a local DuckDB file built from the existing fixtures
  (dbt fixture warehouse plus a small hand-written signals/backtest set):
  each query returns the expected columns and rows.
- `charts.py`: figures have the expected traces and marker counts.
- Pages smoke-tested with Streamlit's `AppTest` against the fixture: each
  page renders without exceptions, the disclaimer is present, the stock
  page opened with `ticker` set in the query parameters shows that stock
  (AppTest cannot click links, so tests set the parameters directly), and an
  unknown ticker shows a friendly message.
- The disclaimer copy equals `digest.DISCLAIMER`.
- A static check that `dashboard/` contains no write SQL keywords.
- Digest links: present with `DASHBOARD_URL`, absent without; escaped.

## Owner actions (cannot be done by Claude)

- Create the share and the app identity in MotherDuck, store the app token
  the hidden way (the guide gives the steps; the builder first checks what
  Lite allows).
- Connect Streamlit Community Cloud to GitHub (the owner has no private app yet, so the one free private slot is available), deploy `dashboard/app.py` as
  a private app, paste the app token into its secrets, and invite friends by
  email.
- Set the repository variable `DASHBOARD_URL`.

## Left to the builder

- Exact page layouts, colours, column choices within the rules above.
- Exact package pins in `dashboard/requirements.txt`.
- How the search box works (selectbox with type-to-filter is fine).
- Whether "Live vs backtest" includes a simple chart.
