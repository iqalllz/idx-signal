# IDX Signal Platform — Design

*2026-12-06 · Status: draft v2, awaiting owner approval*

## Intent and why

The owner wants to learn **data engineering, data analysis and data science**,
and come out with a portfolio project strong enough for a CV. Their hobby is the
**Indonesian stock market (IDX)**, so the project is built around it.

What it does:

1. **Backtests many trading strategies** on every listed IDX stock, under
   realistic IDX trading rules.
2. **Sends daily live signals.** After each trading day it reports which
   strategies were triggered on which stocks. Each signal comes with that
   strategy's track record on that stock.
3. **Profiles each company's business.** It shows what the company does, how
   its revenue splits across business segments, what drives those segments
   (commodities, currency, interest rates), and how the share price has moved
   with those drivers in the past.

**Users:** the owner and a few friends for now. Going public later must stay
possible.

**Possible income later:** the data and research tools may become a product.
That is out of scope now, but the design must not block it.

**Who builds it:** Claude writes the code. The owner studies it and must be able
to explain all of it in an interview.

## Goals

- **Covers all three roles in one coherent project:**
  - **Engineering:** daily ingestion, a warehouse, transformations, data tests,
    a schedule running in the cloud, and CI.
  - **Analysis:** a dashboard and per-stock pages.
  - **Science:** a backtesting engine, honest strategy evaluation, and a
    sensitivity analysis of stocks against their business drivers.
- **Every listed ticker can be analysed:** prices, backtests, signals and
  business profile.
- **Signals run every trading day without the owner's laptop.**
- **Every phase ends with something to demo,** plus a short study guide (see
  Study guides).
- **A public GitHub repo for the code.** Signals and data stay private.

## Non-goals

- Intraday or real-time data. Everything uses end-of-day data.
- Placing orders, broker integration, or automated trading.
- Price forecasts ("this stock will go up X%").
- Public access, sign-up, payments or billing for now.
- A mobile app.

## Anti-goals (failure even if it "works")

- **Backtests that flatter.** This covers look-ahead bias, ignoring fees, lot
  sizes and price limits, tuning and judging on the same years, and showing only
  the best of hundreds of tries. A flattering backtest makes the signals
  dangerous and the CV project embarrassing.
- **A signal shown without its track record and caveats.**
- **Code the owner can't explain.** Prefer plain, readable code over clever
  code. Add no tool only for keywords.
- **Aggressive scraping.** Use polite rate limits and caching, and fetch only
  what is needed.
- **Anything that makes going public later require a rewrite** (for example,
  hard-coded single-user assumptions everywhere).

## Constraints

- **Cost:** free, except two small, capped costs:
  - an AI API bill for the business-profile extraction, hard-capped at
    USD 50 a year;
  - the cloud warehouse is MotherDuck's free Lite plan, with no card on file,
    so it cannot bill at all (see "Amendment 2026-12-07").
- **Owner skill:** some Python and SQL. Code is written to be studied.
- **Legal:**
  - **Data:** Yahoo and IDX data are for personal use, which is fine for a
    private group of friends.
  - **Going public:** this needs a licensed data source, and likely an OJK
    investment-adviser licence (*Penasihat Investasi*) if signals are offered
    as recommendations. See "Going public later".
- **Timing:** IDX closes at 16:00 WIB (Jakarta time). Signals are computed in
  the evening and apply to the **next trading day's open**.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | Build locally first (Python, DuckDB, dbt, Dagster, Streamlit), then move the production run to Google Cloud. | Free, one tool at a time, easy debugging; the migration is a CV story. Cloud skills arrive a little later. |
| B | Cloud from day one. | Most job-ad keywords at once, but cloud setup on top of everything else; easy to get stuck. |
| C | Notebook-first analysis. | Fast results, but it's what most portfolios already look like, and it can't produce daily signals. |

The owner picked **A**. Because of daily signals, the cloud move now happens
early (phase 3), not last.

## Decided by the owner

- Approach A, with this stack:
  - **Python** for ingestion and backtesting;
  - **DuckDB** as the local warehouse;
  - **dbt** for transformations and data tests;
  - **Dagster** for orchestration;
  - **Streamlit** for the dashboard;
  - **MotherDuck** (cloud DuckDB) in production (was BigQuery; see "Amendment 2026-12-07").
- **Claude writes the code; the owner studies it.**
- **Backtest many strategies, and send daily live signals** with entry points
  and historical outcomes.
- **Every ticker can be analysed.**
- **Business-segment insight for each ticker**, linked to how its price moves.
- **Users:** the owner and friends now, with the option to go public later.

## Claude's calls (owner may correct)

### Data sources

| Data | Source | Phase |
|---|---|---|
| Daily prices (OHLCV), all listed stocks, 5-year backfill | yfinance, tickers with `.JK` suffix | 1 |
| IHSG composite index | yfinance `^JKSE` | 1 |
| Ticker universe: name, board, listing date | IDX "Daftar Saham" Excel export, downloaded by hand by the owner (IDX blocks automated access). It has no sector column; sector is filled later. | 1 |
| Delisted companies since 2021 | IDX delisting announcements | 1 |
| Dividends and splits | yfinance corporate actions | 1 |
| Foreign buy/sell per stock per day | **Postponed (owner decision, 2026-12-06).** IDX blocks automated access (HTTP 403). Revisit when a proper source exists (broker data or a licensed IDX feed). | later |
| Annual reports (segment revenue) | IDX company filings (PDF) | 6 |
| Driver data (coal, CPO, nickel, IDR/USD, BI rate) | Free public series (yfinance futures and FX, Bank Indonesia). The builder picks the best free source per driver. | 6 |

**Survivorship bias.** Backtests include delisted stocks wherever their price
history can be found. Where it can't, the backtest report says how many delisted
stocks are missing and warns that results are biased upward.

**Data-source failures.** If IDX blocks automated fetching for a source, that
source falls back to a manual download and the limitation is documented. Price
data is the only source the daily signals strictly depend on.

### Architecture

```
 sources                ingestion (Python,             warehouse                     outputs
                         Dagster assets)
 yfinance  ─┐                                   raw ──dbt──▶ staging ──▶ marts ──┬─▶ backtester (Python) ──▶ backtest results
 IDX site  ─┼──▶ extract → Parquet by date ──▶ (as landed)  (cleaned)   (facts, │                                │
 drivers   ─┤    (idempotent)                                            dims)  ├─▶ signal job (daily) ◀───────────┘
 reports   ─┘──▶ AI extraction → segment JSON ─────────────────────────────▶   │        │
                                                                                │        ├─▶ Telegram digest (private group)
                                                                                └────────┴─▶ Streamlit dashboard (login)
```

- **Raw:** data as received, partitioned by load date, never edited.
- **Staging:** typed, deduplicated, one model per source.
- **Marts (initial):**
  - companies and dates: `dim_company` (with `delisted_on`), `dim_date`
    (IDX trading calendar);
  - prices and flows: `fct_daily_price` (split- and dividend-adjusted and
    unadjusted), `fct_foreign_flow`;
  - backtests: `fct_backtest_trade`, `fct_strategy_performance`;
  - signals: `fct_signal`;
  - business profiles: `fct_segment_revenue`, `fct_driver_sensitivity`.
- **Idempotent loads:** re-running a day replaces that day. Backfills run by
  date range.
- **Data tests:**
  - dbt tests: unique keys, not-null, `high >= low`, volume ≥ 0;
  - a freshness check: today's prices must be present before signals run.
  - A failed test stops the signal job and sends an alert instead of a
    digest.
- **Two dbt targets:** a local DuckDB file for development, MotherDuck for
  production. Models use portable SQL and dbt's cross-database macros, so a
  later move to BigQuery or another warehouse stays possible.

### Backtesting engine

- **Realistic IDX rules:**
  - **Fees:** about 0.15% to buy and 0.25% to sell, including tax, set in
    config;
  - **Lots:** 100 shares;
  - **Price limits (ARA/ARB):** a buy at the upper limit or a sell at the
    lower limit may not fill, so assume no fill;
  - **Tick sizes:** current IDX price bands (Rp1 below Rp200, Rp2 up to Rp500,
    Rp5 up to Rp2,000, Rp10 up to Rp5,000, Rp25 above), held in the rules table;
  - **Rules by date:** fees, ARA/ARB limits and tick sizes live in a rules
    table keyed by date range and board. Historical limit changes (the 2020
    asymmetric ARB and its staged restoration) are modelled as they were on
    each date, not with today's rules. The builder verifies the exact dates
    from IDX announcements.
  - **Special-monitoring board (full call auction):** these stocks are still
    analysed and backtested where their rules can be modelled. They never
    produce live signals; the dashboard flags them.
  - **Position size:** each strategy × ticker is tested as its own single
    position of a fixed amount, **IDR 10 million by default** (configurable).
    This is not a shared-capital portfolio simulation, which is a possible
    later addition.
  - **Liquidity:** no position larger than 5% of the stock's 20-day average
    daily value traded. If the fixed amount doesn't fit, the trade is skipped
    and counted.
- **Timing matches live:** a signal from day *t*'s close enters at day *t+1*'s
  open. No look-ahead.
- **Strategy library:** each strategy is a small, documented Python class with
  parameters. Initial set:
  - moving-average crossover;
  - RSI mean reversion;
  - Donchian breakout;
  - Bollinger band;
  - volume spike;
  - foreign net-buy streak (postponed with foreign-flow data).

  Adding one means adding one file.
- **Honest evaluation:**
  - Parameters are tuned on earlier years and judged only on later years
    (walk-forward).
  - Reports show out-of-sample results only.
  - Reports show how many parameter sets were tried.
- **Tuning is per strategy, across all tickers (or per sector), never per
  ticker.** Tuning per ticker on a handful of trades is curve-fitting.
- **Which pairs may send live signals (qualification):**
  - A strategy × ticker pair qualifies only if its out-of-sample record has at
    least 15 trades and a positive average return after costs.
  - The strategy must also be profitable after costs out-of-sample across all
    tickers pooled.
  - Reports state how many pairs were tested and how many would qualify by
    chance alone.
  - Qualification is recomputed monthly.
  - Pairs that don't qualify are still shown in the dashboard as
    "unqualified", so every ticker can be analysed. Only qualified pairs go
    into the Telegram digest.
- **Per strategy × ticker results:** trades, win rate, average return,
  max drawdown and exposure time, compared with buy-and-hold and IHSG.
- **The engine is built in-house (my call),** not taken from a backtesting
  library. Price limits, lots and fills are what make IDX different, and
  in-house code is easier to explain in an interview.

### Daily signals

- Runs in the evening on trading days, after the price load and data tests pass.
- For each triggered strategy × ticker, shows:
  - the suggested entry (next open);
  - the strategy's exit rule;
  - the out-of-sample track record for that stock;
  - the liquidity label.
- **Delivery:**
  - a **Telegram digest** to a private group;
  - details in the **Streamlit dashboard**: the signal list, a per-stock page
    with a price chart, past backtest trades marked on the chart, and stats.
- **Every signal carries a fixed disclaimer:** strategy output based on past
  data, not investment advice.
- **Signals are followed to their exit:**
  - Each live signal opens a virtual position.
  - The daily job checks exit rules and sends exit alerts.
  - It records the actual outcome after fees.
  - `fct_signal` is a lifecycle table: opened, exited, return.
  - The digest has two sections, "new entries" and "exits today".
  - The dashboard shows **live results against the backtest** for each
    strategy, which is the honesty check.

### Business profiles

- **Extraction:**
  - An AI model (Claude API) reads each company's latest annual report and
    returns segment revenue as structured JSON: segment name, revenue, year,
    and the page it came from.
  - **Cost control:**
    - A cheap text step first finds the segment-note pages (searching for
      "segmen" / "segment information") and sends only those pages to the
      model, never the whole 200–400-page report.
    - Hard cap: **USD 50 a year**, enforced in code.
    - Order of processing: most-traded stocks first, then the rest, so
      every ticker gets a profile within the cap.
  - A sample of results is checked by hand against the PDF.
  - Low-confidence extractions are flagged, not silently stored.
- **Mapping:** each segment is mapped to one or more drivers by a maintained
  mapping table (for example "coal mining" → coal price, IDR/USD).
- **Sensitivity:**
  - Rolling regression of the stock's returns on its drivers' returns, with
    IHSG as a control.
  - The result is shown as "historically moved X% when coal moved 10%", with
    the time window and fit quality.
  - It is described as past sensitivity, not a forecast.

### Users and access

- Telegram: a private group.
- Dashboard: login with an allowlist of email addresses (owner and friends).
- **Going public later is a configuration change plus a checklist, not a
  rewrite.** Single-user assumptions are kept out of the code.

### Phases

Each phase ends with a demo and a study guide.

1. **Collect.**
   - The ticker universe including delisted companies, a 5-year price
     backfill and corporate actions into DuckDB.
   - *Demo:* SQL over 5 years of IDX data.
2. **Model.**
   - dbt staging and marts, adjusted prices, the trading calendar and data
     tests.
   - *Demo:* dbt docs lineage graph.
3. **Automate in the cloud.**
   - Dagster jobs.
   - A daily run on a schedule in the cloud: GitHub Actions cron running
     the pipeline against MotherDuck.
   - Failure alerts, and CI (pytest plus `dbt build` on made-up sample data).
   - *Demo:* a green daily run history.
4. **Backtest.**
   - The engine, the strategy library, walk-forward evaluation and results in
     the warehouse.
   - *Demo:* a strategy report across all tickers.
5. **Signals and dashboard.**
   - The daily signal job, the Telegram digest, and the Streamlit dashboard
     with login.
   - *Demo:* a live digest and the dashboard.
6. **Business profiles.**
   - Annual-report extraction, segment tables, driver data, sensitivity, and
     per-stock profile pages.
   - *Demo:* a profile page for a few well-known stocks.
7. **Going public (later, optional).** See the checklist.

### Study guides

For each phase, a `docs/study/phase-N.md` that explains:

- what was built, in plain words;
- a walk through the key files;
- why each tool and design choice was made, and what the alternatives were;
- 5–10 likely interview questions with short answers.

The code itself is commented where the *why* isn't obvious.

### Going public later (checklist, not in scope)

- Get legal advice on the OJK licence before offering signals to the public.
- Replace Yahoo and scraped IDX data with a licensed data feed.
- Open sign-up and authentication, terms of service, and rate limits.
- Cost review for running at public scale.

## Amendment 2026-12-07: MotherDuck instead of BigQuery

- **Why:** Google Cloud would not link billing without a payment card (and an
  IDR 400,000 card hold). The owner declined. The BigQuery sandbox needs no
  card but deletes every table after 60 days, which would erase the price
  history.
- **Decision (owner):** production runs on MotherDuck's free Lite plan, with no
  card. Without a card MotherDuck throttles instead of billing, so the
  "free" constraint holds by construction.
- **What changes:** the cloud raw layer becomes tables `raw.universe`,
  `raw.prices` and `raw.actions` in the MotherDuck database `idx_signal`, with
  the same columns as the local raw views. Re-running a day deletes and
  re-inserts that `load_date` in one transaction. The dbt `prod` target is
  dbt-duckdb pointed at `md:idx_signal`. GitHub Actions authenticates with a
  MotherDuck access token stored as a repository secret.
- **What does not change:** the models, the daily fetch, Dagster and the
  schedule.
- **Where the raw data lives (correction, 2026-12-07):** the laptop's raw
  Parquet is the source of truth only for data up to the one-off
  `idx cloud-bootstrap`. The scheduled job runs on an ephemeral GitHub runner,
  so from its first run those days' raw rows exist only in MotherDuck's
  `raw.*` tables; MotherDuck is not a rebuildable copy of the laptop files. A
  command to pull cloud days back to local Parquet is a possible later
  addition (not built).

## CV deliverables

- A public GitHub repo with:
  - a README with an architecture diagram and setup in a few commands;
  - the study guides.
- Demo screenshots or a recorded walkthrough of the private dashboard.
- 1–2 written pieces, for example "Why most IDX backtests lie: survivorship
  bias, ARA/ARB and fees".

## Left to the builder

- Folder structure, package manager (suggest `uv`), naming, linting.
- Exact table and column names beyond the marts listed.
- Hosting for the dashboard with an email-allowlist login, within the free tier.
- The AI model choice and prompt design for extraction, within the cost
  constraint.
- The exact source per driver series.
- Default exit rules and parameter grids per strategy.
