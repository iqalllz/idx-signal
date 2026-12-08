# Phase 4 design: Backtest

Date: 2026-12-08. Parent spec:
`docs/superpowers/specs/2026-12-06-idx-data-platform-design.md` (section
"Backtesting engine" and Phases → 4). This document adds the decisions made
for phase 4; where it is silent, the parent spec rules.

## Intent

Test five trading strategies on every IDX stock under realistic IDX rules,
judge them honestly, and store the results so that phase 5's evening signal
job can tell which strategy × stock pairs have earned the right to send
signals. The owner studies the code and must be able to defend every number
in an interview, so honesty and readability beat speed and cleverness.

**Demo:** a strategy report across all tickers: per strategy, out-of-sample
results pooled over all stocks, how many pairs qualify, how many would
qualify by chance, and comparison with buy-and-hold and IHSG.

## Goals

- An in-house engine that models IDX rules: fees, 100-share lots, ARA/ARB
  no-fill, tick sizes, rules by date and board, the 5% liquidity cap, a fixed
  IDR 10 million position, entry at the next day's open.
- Five strategies, one small documented file each.
- Rolling walk-forward evaluation; reports show out-of-sample results only.
- Results in the warehouse (dev DuckDB and MotherDuck), refreshed monthly by
  GitHub Actions.
- A study guide `docs/study/phase-4.md`.

## Non-goals

- Shared-capital portfolio simulation (possible later).
- Live signals, Telegram, dashboard (phase 5).
- Foreign net-buy strategy (postponed with foreign-flow data).
- Tuning per ticker. Backtesting libraries (backtrader, vectorbt, …).
- Intraday fills: everything uses end-of-day OHLC.

## Anti-goals

- **Any look-ahead.** A decision on day *t* may use only data up to *t*'s
  close. A test proves it: changing prices after *t* must not change any
  signal on or before *t*.
- **Reporting in-sample numbers** anywhere a reader could mistake them for
  results.
- **Hiding how many things were tried.** Every report states parameter sets
  tried and pairs tested.

## Approaches

**Evaluation split** (owner chose B):
- A. One split, tune 2021–2023, judge 2024–2026: simplest, ~2 judged years.
- **B. Rolling, one year at a time:** tune on all years so far, judge the next
  year, step forward. ~3.9 judged years (2023 → 2026 year to date). Chosen.
- C. Fetch 10 years first: more data but patchier delisted coverage
  (survivorship bias).

**Where it runs** (owner chose A):
- **A. Monthly GitHub Actions job** reading prices from MotherDuck and writing
  results back; also runnable on the laptop against the local warehouse.
  Chosen: no laptop needed, ~10–20 of 2,000 free minutes a month.
- B. Laptop then upload: goes stale when forgotten; the laptop lacks the days
  only MotherDuck has.

## Decisions

### Data in

- Read from `fct_daily_price` (+ `dim_company`, `dim_date`) through one
  DuckDB connection: the local warehouse on `--target dev`, MotherDuck on
  `--target prod` (same `cloud.connect()` as phase 3).
- **Indicators use adjusted prices** (`adj_*`), so splits and dividends don't
  create fake jumps.
- **Fills, lots, ticks and limits use as-traded prices** (`*_traded`), because
  those are the prices that existed in the market that day.
- **Trade return** is measured on adjusted prices between the entry and exit
  fills (so a split or dividend during a hold is handled), applied to the
  rupiah amount actually invested after lot rounding.
- Days without trades (`has_trade` false) never fill.

### IDX rules table

- A seed `seeds/idx_trading_rules.csv` (or a few small seeds) keyed by
  date range and board, holding: buy fee, sell fee, ARA % and ARB % by price
  band, tick size by price band.
- Fees default 0.15% buy, 0.25% sell (config).
- Ticks: Rp1 < 200, Rp2 < 500, Rp5 < 2,000, Rp10 < 5,000, Rp25 above.
- ARA/ARB history from 2021 onward, including the asymmetric 7% ARB and its
  staged restoration in 2023. **The builder verifies every date and
  percentage from IDX announcements** and cites the source in the seed's
  comments or study guide.
- **Board history is unknown** *(Claude's call)*: `dim_company.board` is only
  today's board, and no free board-history source exists. All history is
  tested with main/development-board rules. Stocks currently on the
  acceleration or special-monitoring board are still tested that way but
  flagged "board history unknown" in reports; they never send live signals
  anyway (parent spec). The rules table still has a board column so real
  board history can be added later without a redesign.

### Fills

- Signal at day *t*'s close → order for *t+1*'s open (as traded).
- **Buy** does not fill if *t+1*'s open is at or above the ARA price
  (previous close + ARA %, rounded to tick). It is not retried; the signal is
  dropped and counted.
- **Sell** does not fill if the open is at or below the ARB price; it is
  retried at each next open until it fills (the position stays open, as in
  real life).
- **Lots:** shares = floor(IDR 10,000,000 / (price × 100)) × 100; zero lots →
  skipped and counted.
- **Liquidity:** skip if the position exceeds 5% of the 20-day average daily
  value traded, measured up to day *t*. Counted.
- **One position per strategy × stock at a time.** New entry signals while a
  position is open are ignored.
- **No-trade days and delistings** *(Claude's call)*: a buy for a day without
  trades is dropped and counted. A sell waits for the next traded day. If the
  stock never trades again in the data (delisted or long suspension), the
  position is closed at its last traded close and flagged `forced_exit`; the
  report counts these and warns that the real outcome was probably worse.

### Strategies

Each is a small class: name, parameter grid, `signals(prices) → entry/exit
flags` computed only from data up to each day. Exits: the strategy's own exit
rule plus a **20-trading-day time stop** (same for all). Long only (IDX retail
shorting is not practical).

| Strategy | Entry | Exit |
|---|---|---|
| Moving-average cross | fast MA crosses above slow MA | fast crosses below slow |
| RSI mean reversion | RSI(n) crosses below lower level | RSI crosses above exit level |
| Donchian breakout | close above highest high of n days | close below lowest low of m days |
| Bollinger band | close below lower band (n, k) | close back above middle band |
| Volume spike | volume > x × 20-day average and close up on the day | after h days (h ≤ 20) |

Grids: about 10–20 parameter sets per strategy; exact grids are the
builder's call and are listed in the study guide.

### Walk-forward

- Years with prices: 2021 → 2026 (2026 partial). Indicator warm-up uses the
  first months of 2021.
- **Folds:** test year Y = 2023, 2024, 2025, 2026; tune on 2021 … Y−1
  (expanding window).
- **Tuning target (per strategy, pooled over all stocks):** mean net return
  per trade after costs; a parameter set needs ≥ 30 tuning trades to be
  eligible. Ties → fewer trades loses (prefer the more-tested set).
- The chosen set for each fold is stored, so the report can show which
  parameters were used each year and how stable that choice was.
- A trade belongs to the fold of its **entry** date.
- **Tuning never sees test-year prices** *(Claude's call)*: a tuning trade
  still open at the end of year Y−1 is force-closed at Y−1's last close.
- A trade still open at the end of the data is closed at the last close and
  flagged `open_at_end`; it is shown in reports but **excluded from
  qualification and pooled means** *(Claude's call)*.
- **Live parameters** *(Claude's call)*: each run also tunes once more on all
  data up to the run date and stores it as fold `live` in
  `backtest.fold_params`. Phase 5 signals use these. The out-of-sample record
  is the record of the *procedure* ("tune on all past years, trade the
  next"), which is exactly what the live set is, and the study guide
  explains this.

### Qualification (parent spec, made concrete)

Computed over all out-of-sample trades (2023 → now):
- pair: ≥ 15 trades and mean net return > 0;
- strategy: pooled mean net return > 0 across all stocks.
- **Chance baseline** *(made concrete by Claude)*: for each strategy × stock,
  take its out-of-sample trades and give each one a random entry date in the
  same test years, keeping that trade's realised holding length. Random
  trades pass the same fill rules (ARA, liquidity, lots, one position at a
  time). Then apply the same **pair** test (≥ 15 trades, mean > 0). Repeat 20
  times with fixed seeds and report the average number of pairs that
  "qualify". This tells the reader how many qualifiers luck alone produces.
- Unqualified pairs are kept and labelled.

### Metrics per strategy × stock (out-of-sample)

Trades, win rate, mean and median net return per trade, total compounded
return, max drawdown of the trade-by-trade equity curve, exposure (% of days
in a position), skipped counts (limit, liquidity, lots), and benchmarks:
buy-and-hold of the same stock and IHSG over the same out-of-sample period.

### Storage

- Python writes to schema `backtest` in the warehouse:
  `backtest.runs` (run id, timestamp, git commit, data end date, grid sizes),
  `backtest.trades` (every out-of-sample trade, with run id, fold, params),
  `backtest.fold_params` (chosen parameters per strategy × fold, plus
  `live`, with parameter sets tried and eligible),
  `backtest.skips` (per strategy × stock × fold: ARA no-fill, liquidity,
  zero-lot and no-trade-day counts),
  `backtest.chance_baseline` (per strategy × repeat: pairs that "qualified"),
  and coverage counts on `backtest.runs` (stocks tested, delisted included,
  delisted without prices, flagged boards) *(tables added by Claude so the
  report reads only from the warehouse)*.
  Each run replaces the previous run's rows (latest run wins), in one
  transaction.
- **dbt** builds `fct_backtest_trade` and `fct_strategy_performance` (metrics,
  benchmarks, qualification flag) from those tables, so phase 5 reads plain
  marts. CI keeps using made-up sample data.

### Running

- CLI: `idx backtest --target dev|prod` (runs the engine, writes results,
  runs the dbt models) and `idx backtest-report --target dev|prod` (writes
  the demo report as Markdown).
- **Report location:** `data/reports/backtest-YYYY-MM.md`, git-ignored,
  because signals and data stay private and the repo may become public.
- **Workflow:** `.github/workflows/monthly-backtest.yml`, cron on the 1st of
  each month after the daily run (exact time builder's call), plus manual
  dispatch; uses the `MOTHERDUCK_TOKEN` secret; the Actions summary shows only
  counts (runs, trades, qualifying pairs), not per-stock results.
- Survivorship: the report states how many delisted stocks are included and
  how many have no prices, with the parent spec's warning.

### Testing

- Hand-computed fixtures for: lot rounding, tick rounding, ARA no-fill, ARB
  retry, fees, liquidity skip, time stop, one-position rule, split during a
  hold, a trade open at the data end.
- The look-ahead test above, for every strategy.
- Walk-forward: tuning never sees test-year data (assert on fold boundaries).
- A small end-to-end run on the sample data in CI.

## Left to the builder

- Module layout (suggest `src/idx_signal/backtest/` with `rules.py`,
  `engine.py`, `strategies/`, `walkforward.py`, `report.py`).
- Exact parameter grids, cron time, column names beyond those above.
- Whether metrics are computed in dbt or Python where both are easy (dbt
  preferred for the performance mart).
- Performance tuning, as long as a full run fits comfortably in a GitHub
  Actions job (target under 20 minutes).
