# idx-signal

A learning project built around the Indonesian stock market (IDX). The long-term
goal is to backtest many trading strategies on every listed IDX stock under
realistic IDX rules, send daily signals about which strategies triggered on
which stocks, and profile what each company's business really depends on
(commodities, currency, interest rates). It is meant to teach data engineering,
data analysis and data science in one coherent project, and to be explainable
end to end in a job interview. The full design is in
`docs/superpowers/specs/2026-12-06-idx-data-platform-design.md`.

**Phase 1 (collect)** gathers the raw data (the list of tickers, daily prices,
dividends and splits) and puts a SQL layer on top. **Phase 2 (model)** cleans
that raw data with dbt and builds the tables later phases read. There are no signals yet. **Phase 3 (automate)** runs the whole pipeline every
weekday on GitHub Actions and stores the production data in MotherDuck (cloud
DuckDB). Days loaded by that job exist only there; the laptop's Parquet files
cover the data up to the one-off bootstrap. **Phase 4 (backtest)** tests five
trading strategies on every stock with an in-house engine under IDX rules, and
reports only out-of-sample results next to a luck baseline. **Phase 5a
(signals)** runs after the daily job: it checks which strategy x stock pairs
that may signal fired today, tracks each signal as a virtual position with the
backtest engine's own rules, and sends a digest to a private Telegram group
(plus an alert if the job fails). **Phase 5b (dashboard)** is a private, phone-first Streamlit app that reads
the warehouse through a read-only MotherDuck share: today's signals, a page per
stock, a live-versus-backtest honesty check and the strategy report. Each digest
line links to the stock's page. **Phase 5c (gate and trial)** judges whole rules
instead of single stocks and follows the rules that pass every evening without
sending them (`idx trial`), until they have proved themselves on new days.
**Phase 6 (portfolio)** replays the saved trades with limited money, for the digest
and for each rule, and compares choosing by past record with random picks. **Phase 7
(React site)** is the whole dashboard rebuilt as a website in React and TypeScript
([`web/`](web/README.md)), with a stock search. It is made to run on Cloudflare behind
a login, updated by the evening job; the steps to put it online are in
[`docs/setup/website.md`](docs/setup/website.md).

## Setup

You need [uv](https://docs.astral.sh/uv/) installed. Then, from this folder:

```
uv sync
uv run pytest -q             # tests should pass
uv run ruff format --check   # formatting should be clean
uv run ruff check            # style check should be clean
```

## Run order

```
uv run idx universe          # 1. build the ticker list (listed + delisted)
uv run idx backfill-prices   # 2. download prices for every ticker + IHSG
uv run idx init-warehouse    # 3. create the DuckDB views over the raw files
uv run idx coverage          # 4. report which tickers have prices
```

Details:

- `idx universe` tries the IDX website, which is blocked (see limitations), and
  falls back to `seeds/companies.csv` plus `seeds/delisted.csv`.
- `idx seed-companies PATH` regenerates `seeds/companies.csv` from a
  hand-downloaded Daftar Saham Excel file. To refresh the stock list: download
  the file again, save it under `seeds/raw/` (git-ignored), run
  `uv run idx seed-companies seeds/raw/<file>.xlsx`, check `git diff
  seeds/companies.csv`, commit, then re-run `idx universe`.
- `idx backfill-prices` takes `--start` (default 2021-12-01), `--end` (default
  today in Jakarta) and `--load-date` (default today in Jakarta). It takes a
  while because it pauses politely between batches. If it is interrupted, run
  it again with `--load-date` set to the original date (it prints that date
  before it starts downloading, and the folder name
  `data/raw/prices/load_date=...` shows it). Tickers already saved are skipped.
- `idx init-warehouse` can be re-run any time; it just refreshes the views.
- `idx coverage` prints a summary and writes `data/coverage_report.csv`.

Then open the warehouse and explore:

```
uv run python -c "import duckdb; print(duckdb.connect('data/warehouse.duckdb', read_only=True).sql('SELECT count(*) FROM raw.prices'))"
```

Open it with `read_only=True`: a read-write session locks the file, and
`idx backfill-prices` and `idx init-warehouse` would then fail until you close
it. (Or use `duckdb -readonly data/warehouse.duckdb` if you have the DuckDB
command line installed.) The study guide, `docs/study/phase-1.md`, has five
queries to try.

**Several load dates.** Each backfill run writes its own `load_date=` folder,
so running on a new day stores every price row again, and `raw.prices` can then
hold each day once per load date. You do not need to handle that yourself: the
dbt staging models in Phase 2 keep only the newest load, so query the marts
(next section), not `raw`. (`idx coverage` already counts each date once.)

## Phase 2: model (dbt)

dbt ("data build tool") runs SQL files in order and tests the results. Here it
turns the raw views into clean tables inside the same `data/warehouse.duckdb`.
The project lives in `transform/`. Run it after the Phase 1 commands:

```
uv run idx universe          # 1. build the ticker list
uv run idx backfill-prices   # 2. download prices
uv run idx init-warehouse    # 3. create the raw views
uv run idx coverage          # 4. (optional) coverage report
uv run idx transform         # 5. build staging views and marts tables, run tests
```

`idx transform` refreshes the raw views (and adds an empty `raw.actions` view
if no ticker has any dividend or split yet), runs `dbt deps` once if needed
(this needs the network to download `dbt_utils`; offline it stops with a
one-line error), then `dbt build`: every model plus
its tests. `--select NAME` builds just one model (and, with dbt's `+` syntax,
its parents). Close any open DuckDB session first: the file allows one writer.

What it builds:

- **Staging** (schema `staging`, views): `stg_universe`, `stg_prices`,
  `stg_actions`. Light cleaning of one raw table each, and only the newest
  load of every row.
- **Marts** (schema `marts`, tables): the finished tables to query.
  - `marts.fct_daily_price`: one row per ticker per trading day (stocks and the
    IHSG index), with Yahoo's prices, our best reconstruction of the price that
    printed on IDX (`close_traded` etc., with `is_tick_consistent` telling you
    whether it can be a real IDX price), dividend-adjusted prices,
    `value_traded`, `has_trade` and `return_1d`.
  - `marts.dim_date`: the trading calendar (one row per IHSG trading day, with
    previous/next day and a month-end flag, NULL on the last loaded day).
  - `marts.dim_company`: one row per ticker, with listing status, board and
    price-history coverage (`last_trade_date`, `has_prices`).

Real run on 2026-12-06: `fct_daily_price` 1,011,496 rows, `dim_date` 1,203,
`dim_company` 975. dbt summary: PASS=35 WARN=3 ERROR=0. The three warnings are
expected, and none blocks the build:

- 43 rows where open or close lie outside the day's [low, high] (a Yahoo
  glitch);
- 10,616 traded stock rows with `is_tick_consistent = false`: the reconstructed
  close is not a price IDX allows (Yahoo adjusted for something that is not a
  recorded split, such as a rights issue);
- 170 stock rows with a daily return above 35% in size, beyond IDX's
  auto-reject limits.

**Query the marts, not raw.** Use `marts.fct_daily_price`,
`marts.dim_date` and `marts.dim_company`. They are already deduplicated
(the staging views keep the newest load), so you no longer filter `raw` to the
latest `load_date`. The raw tables can still hold several load dates, so only
touch them if you are debugging.

```
uv run python -c "import duckdb; print(duckdb.connect('data/warehouse.duckdb', read_only=True).sql('SELECT count(*) FROM marts.fct_daily_price'))"
```

**See the lineage graph.** dbt can draw which model depends on which. The
profile reads the warehouse path from `IDX_WAREHOUSE_PATH` (`idx transform`
sets it for you from `config.warehouse_path()`), so set it yourself when you run
dbt directly:

```
export IDX_WAREHOUSE_PATH="$PWD/data/warehouse.duckdb"
uv run dbt docs generate --project-dir transform --profiles-dir transform
uv run dbt docs serve --project-dir transform --profiles-dir transform
```

`docs generate` writes a catalog to `transform/target/` (git-ignored). `docs
serve` starts a local website and keeps running (Ctrl-C to stop); open the URL
it prints (usually http://localhost:8080), click a model, then the green
lineage button at the bottom right to see the graph. Close other DuckDB
sessions first.

**Setup note.** `dbt-core` is pinned below 1.12 in `pyproject.toml`, because
dbt 1.12's dependencies failed SSL verification on the author's machine.

The study guide, `docs/study/phase-2.md`, walks through every model and has five
queries to try.

## Phase 3: automate (daily run and MotherDuck)

Phase 3 adds a daily job that fetches new prices, loads them to MotherDuck and
rebuilds the dbt models, without you running anything. Local commands still
work on DuckDB with no cloud credentials. (The first plan used Google BigQuery;
it needs a payment card and its free sandbox expires after 60 days, so the
cloud is MotherDuck instead. See the study guide.)

**Run the daily job on your laptop (DuckDB, no cloud):**

```
uv run idx daily --target dev
```

It runs five steps in order: refresh the ticker list, fetch the last few days
of prices (and fully re-download any stock with a dividend or split, or with no
full history yet), skip the cloud load (dev only), run `dbt build` on
DuckDB, and print a short summary. On a weekend or IDX holiday it prints
"Daily run succeeded." having written nothing. Like `idx backfill-prices`, it
calls Yahoo, so on a fresh machine with no local data it downloads every stock's
full history first and takes a while. `--load-date YYYY-MM-DD` sets the folder
date (default: today in Jakarta).

**Build the marts in MotherDuck:**

```
uv run idx transform --target prod    # dbt build against MotherDuck (needs MOTHERDUCK_TOKEN)
```

**One-off cloud setup.** After you have followed
[`docs/setup/motherduck.md`](docs/setup/motherduck.md) (free account, token in
a GitHub secret and your Keychain):

```
MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-motherduck -w)" uv run idx cloud-bootstrap
```

It copies every local raw partition to MotherDuck, then runs `dbt build` on
prod.

It is safe to re-run: each (source, day) partition is replaced, never
duplicated.

**The two GitHub workflows** (`.github/workflows/`):

- `ci.yml` runs on every push and pull request: format check, lint and tests.
  It needs no secret and never touches MotherDuck.
- `daily.yml` runs `idx daily --target prod` at 11:17 UTC (18:17 WIB) Monday to
  Friday, with retries at 19:47, 21:23 and 05:41 WIB because GitHub sometimes
  starts a scheduled run many hours late or skips it. A retry after a good run
  sends nothing new. Until 17:00 WIB a run still covers the evening before, and
  it loads any day an earlier run missed. It also runs on demand from the
  Actions tab ("Run workflow", or
  `gh workflow run daily.yml`). The button, that command and the schedule only
  work once `daily.yml` is on the default branch (`main`). Two runs never
  overlap. A holiday run succeeds with "no new trading data". When a scheduled
  run fails, GitHub emails the user who last edited the cron line (turn on
  Actions notifications under GitHub, Settings, Notifications). Each run writes a
  short summary on its run page. After the pipeline step, a "Send signals" step
  runs `idx signals --target prod`, then "Track rules on trial" runs
  `idx trial --target prod` (phase 5c; sends nothing), and a final step sends a
  Telegram alert if anything failed (phase 5a below).

**See the job graph in the Dagster UI:**

```
uv run dagster dev -m idx_signal.pipeline
```

Open the URL it prints (usually http://localhost:3000), pick `daily_job`, and
look at the five steps. (The web UI package, `dagster-webserver`, is in the
dev dependencies, so `uv sync` installs it.) In the UI's launchpad you
must supply the run config (`target`, `load_date` for each op); the easy way to
run the job is `idx daily`.

**Cost guardrails.** The MotherDuck account is on the free Lite plan with no
card, so it cannot bill: past a free limit it throttles instead (see
https://motherduck.com/product/pricing/ for the current Lite limits). The workflow
has a 45-minute timeout. A normal run is expected to take a few minutes, but
no cloud run has happened yet, so the real time is not measured; check the
first runs against the free monthly GitHub Actions minutes.

The study guide, `docs/study/phase-3.md`, walks through the code, the design
choices and queries to try.

## Phase 4: backtest

Phase 4 tests five strategies (moving-average cross, RSI mean reversion,
Donchian breakout, Bollinger band, volume spike) on every IDX stock. The engine
models fees, 100-share lots, ARA/ARB price limits that changed over time (the
dated table is `seeds/idx_trading_rules.csv`), tick sizes, a 5% liquidity cap
and entry at the next day's open. Parameters are tuned year by year on the
past only (walk-forward, test years 2023 to now) and only out-of-sample trades
are reported. A chance baseline counts how many strategy x stock pairs would
"qualify" (at least 15 out-of-sample trades and a positive mean net return
after costs) with random entry dates. A pair only **may signal** (the flag
`may_signal` that phase 5 will use) when it qualifies and its strategy is also
positive overall.

```
uv run idx backtest --target dev          # engine + results + dbt marts, about 3 min
uv run idx portfolio --target dev         # replays the saved trades with limited money, about 3 min
uv run idx backtest-report --target dev   # writes data/reports/backtest-YYYY-MM.md
```

`--target prod` does the same against MotherDuck (needs `MOTHERDUCK_TOKEN`).
`idx backtest` writes the `backtest.*` tables and the dbt marts
`marts.fct_backtest_trade` and `marts.fct_strategy_performance`. The report is
git-ignored (it has per-stock results). Close other DuckDB sessions first.

The monthly workflow `.github/workflows/monthly-backtest.yml` runs
`idx backtest --target prod`, then `idx portfolio --target prod`, on the 1st of each
month at 13:00 UTC and on demand; its summary shows counts only. It shares a concurrency group with
`daily.yml`.

Real run on 2026-12-08 (data to 2026-12-04): 917 stocks, 24,378 closed
out-of-sample trades, 211 qualifying pairs against 159.7 expected by chance
(`volume_spike` 206 vs 153.9, `donchian` 5 vs 5.8, the rest none). Almost
nothing beats luck. Survivorship bias is large (prices for 1 delisted stock,
none for 31), so results are biased upward. Not investment advice.

`idx portfolio` fills `backtest.portfolio_results` and `backtest.portfolio_daily`, which
the dashboard's Portfolio page shows. How it works and what came out:
`docs/study/phase-6.md`.

The study guide, `docs/study/phase-4.md`, walks through the code, the design
decisions, the known limits and interview questions.

## Phase 5a: daily signals and the Telegram digest

Every trading evening, a step in `daily.yml` (after the price load and dbt
tests) replays the backtest engine over all days since go-live for every pair
that may signal, sends one digest to a private Telegram group (new entries,
exits, results since the last digest, a disclaimer) and records every announced
decision so a sent digest never changes. A missed day is caught up on the next
run (digests marked LATE). If any step of the job fails, an alert goes to the
same group. A run that starts before Yahoo has finished the day (often after
midnight) waits for a later one instead; missing prices become an alert at
07:00 the next morning. The Actions log shows counts only, never tickers.

```
uv run idx signals-snapshot --target prod   # once: copy the backtest's pairs into a snapshot
uv run idx signals --target dev             # preview: prints the digest, sends nothing
uv run idx signals --target prod            # what the workflow runs (needs the 3 secrets)
uv run idx signals --target prod --resend --date YYYY-MM-DD   # send a stored digest again
uv run idx trial --target prod              # follow the rules on trial; sends nothing
uv run idx alert --reason "setup test"      # send the failure alert (needs the Telegram vars)
```

`idx signals` builds `signals.*` tables and the dbt mart `marts.fct_signal`
(one row per entry signal, from signalled to closed). Close other DuckDB
sessions first. One-off setup (bot, private group, secrets, bootstrap):
[`docs/setup/telegram.md`](docs/setup/telegram.md); do its steps 1 to 6 before
merging phase 5a into `main` and the bootstrap (step 7) at the merge. Signals
only exist from the first trading day after the snapshot's data date, and the
first run catches up every trading day since then (LATE digests); while no
digest has been sent, `idx signals-snapshot --replace-unused` resets that
date (see the guide). The holiday list
(`seeds/idx_holidays.csv`) covers 2026 and 2027 and needs a yearly refresh.
Not investment advice.

Architecture of the evening (phase 5a on top of phase 3 and 4):

```
 daily.yml:  idx daily (prices -> MotherDuck -> dbt) ──ok──► idx signals ──► Telegram digest
                                                               │  ▲
                              backtest.* ─ snapshot ─► signals.snapshots, signals.decisions
                                                               │
                                       replay (engine, live) ─► signals.positions ─dbt─► marts.fct_signal
             any step failed ──────────────────────────────► idx alert ──► Telegram alert
```

The study guide, `docs/study/phase-5a.md`, walks through the replay, the frozen
decisions, the design choices, the known limits and interview questions.

## Phase 5b: the dashboard

A private Streamlit app (`dashboard/`, four pages: Today, Stock, Live vs
backtest, Strategies) hosted on Streamlit Community Cloud. It only reads. It
signs in to MotherDuck as a separate service account that can read one
restricted share of the warehouse and nothing else (the free Lite plan has no
read-only tokens, so the share provides the read-only guarantee). Queries are
cached for 6 hours. When the repository variable `DASHBOARD_URL` is set, each
entry and exit line in the digest gets a `chart` link to the stock's page.

Each signal shows why it fired, what the rule does next, and every past trade as a
dot, because the average alone misleads: most pairs that may signal have a typical
(median) trade that loses money.

```
MOTHERDUCK_TOKEN=... uv run idx dashboard-share --grantee idx_dashboard    # once, owner token: create the share, grant the service account
MOTHERDUCK_TOKEN=... uv run idx dashboard-check --share-url 'md:_share/idx_signal_dashboard/...'   # dashboard token: proves it can read and cannot write
IDX_DASHBOARD_DB=data/warehouse.duckdb uv run streamlit run dashboard/app.py  # local preview, no token
```

Setup (service account, share, deploy, invitations, phone checklist):
[`docs/setup/dashboard.md`](docs/setup/dashboard.md). The app installs only
`dashboard/requirements.txt`, not the pipeline's dependencies.

```
 phone <- Telegram digest link -> Streamlit Community Cloud (private, invited emails)
                                     | service-account token, read-only share
                                     v
 MotherDuck: idx_signal -> restricted share (auto-updating) -> marts.*, signals.*, backtest.*
```

The study guide, `docs/study/phase-5b.md`, walks through the files, the access
design, the caching and compute budget, the honesty page and interview
questions.

## Architecture (Phase 1)

```
 seeds/companies.csv  ─┐   (from the hand-downloaded IDX "Daftar Saham" Excel)
 seeds/delisted.csv   ─┼─► idx universe ─────────► data/raw/universe/load_date=.../universe.parquet
                       │
 Yahoo Finance        ─┴─► idx backfill-prices ──► data/raw/prices/load_date=.../<TICKER>.parquet
 (via yfinance)                                  └► data/raw/actions/load_date=.../<TICKER>.parquet
                                                         │
                                          idx init-warehouse (views, no copies)
                                                         ▼
                                    data/warehouse.duckdb:  raw.universe
                                                            raw.prices
                                                            raw.actions
                                                         │
                                                  idx coverage ─► data/coverage_report.csv
```

Raw is one file per (source, load_date, name). A rerun of the same load_date
replaces that file; a new load_date adds new files and keeps the old ones.
Content is minimally reshaped (long format, snake_case column names, all-empty
rows dropped, dividends and splits split out into `actions`) but never cleaned
or deduplicated: that is phase 2's staging job. The `raw` schema in the DuckDB
file holds no data of its own, only views; the dbt models add `staging` views
and `marts` tables on top (Phase 2 above), so the whole file can be deleted and
rebuilt at any time. Everything under `data/` is git-ignored.

## Known limitations

- **IDX blocks automated access** (HTTP 403), and we do not try to get around
  that. The stock list comes from the IDX "Daftar Saham" Excel file downloaded
  by hand and converted to `seeds/companies.csv` (943 tickers). It is a manual,
  point-in-time snapshot; refresh it by downloading the file again.
- **Foreign flow is postponed.** IDX's trading summary (foreign buy/sell) is
  blocked too. Revisit with broker data or a licensed feed. There is no
  foreign-flow code in this phase.
- **Delisted companies are poorly covered.** `seeds/delisted.csv` has 32 rows
  and is partial: nothing between 2021-12 and 2023-12. Yahoo has prices for
  only 1 of the 32 delisted tickers. Backtests on this data will therefore
  have **survivorship bias** (they only see companies that survived), which
  flatters results.
- **27 listed tickers have no Yahoo data**, probably because they have been
  suspended for a long time: ARMY BTEL CBMF CPRI ETWA GAMA HKMU HOME HOTL IIKP
  JSKY KBRI MAGP META NUSA OCAP POOL POSA PURE RIMO SCPI SIMA SMRU TECH TRAM
  TRIO WSKT.
- **Yahoo pads suspended stocks with zero-volume rows.** About 62,700 of the
  1.01 million price rows (6%) have `volume = 0`: Yahoo repeats a stale close
  for days when a stock was suspended or did not trade. So `last_price_date` is
  not a "still trading" signal, and phase 2 and the backtester must treat
  `volume = 0` as "no trade". See the TELE example in `docs/study/phase-1.md`.
- **No sector column.** The Daftar Saham file does not contain sectors, so
  `sector` is empty for every company.

Real run on 2026-12-06: 975 tickers requested, 917 with prices (plus IHSG), 58
empty (31 delisted + 27 listed). See `docs/sources.md` for the full results.

## More

- `docs/study/phase-1.md`: walk through the code, the reasons behind the
  design, queries to run, and interview questions.
- `docs/study/phase-2.md`: the same for the dbt models and marts.
- `docs/study/phase-3.md`: the same for the daily pipeline, the workflows and
  MotherDuck.
- `docs/study/phase-4.md`: the same for the backtest engine, walk-forward
  testing and the chance baseline.
- `docs/study/phase-5a.md`: the same for the daily signals, the Telegram
  digest and the alert.
- `docs/study/phase-5b.md`: the same for the dashboard, the read-only share and
  the honesty page.
- `docs/study/phase-5c.md`: the same for the rule gate, the two new rules and
  the silent trial.
- `docs/setup/motherduck.md`: the one-off MotherDuck and GitHub setup.
- `docs/setup/telegram.md`: the one-off Telegram bot, group and secrets setup.
- `docs/setup/website.md`: the one-off Cloudflare account, login and upload for the
  React site.
- `docs/setup/dashboard.md`: the one-off service account, share, Streamlit
  deploy and viewer invitations.
- `docs/sources.md`: what was probed, what is blocked, and the real backfill
  results.
