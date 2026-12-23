# Phase 2 study guide: modelling the data with dbt

Written for you, the owner, to read before an interview. Jargon is explained
the first time it appears.

## What we built

Phase 1 left us with raw Parquet files and DuckDB views over them. Raw data is
messy: the same day can appear several times (one copy per download), types are
odd, and Yahoo's prices are not quite what traded on the exchange. Phase 2 turns
that into clean tables, using **dbt**.

**dbt** ("data build tool") is a program that runs a folder of SQL files in the
right order. Each `.sql` file is a **model**: one `SELECT` statement that dbt
saves as a view or a table. Models refer to each other with `{{ ref('name') }}`,
and from those references dbt works out the order and can draw a dependency
graph (the **lineage graph**). dbt also runs **tests**: small checks written in
YAML ("this column is never null", "high is at least low").

The models come in two layers:

- **Staging** models do light cleaning of one raw table each (deduplicate, fix
  types). Their schema is `staging`.
- **Marts** (the finished tables the rest of the project reads) have schema
  `marts`. Two are **dimensions** (small tables describing things: dates,
  companies) and one is a **fact** table (the big table of measurements: one
  row per stock per day). Together they are the start of a "star schema".

Lineage, left to right:

```
raw.universe -> stg_universe -> dim_company -+
raw.prices   -> stg_prices ---> dim_company  |
                    |                        +-> (tested against) fct_daily_price
                    +--------> dim_date ------> fct_daily_price
raw.actions  -> stg_actions ---------------->   fct_daily_price
                    stg_prices -------------->  fct_daily_price
```

In words: `dim_company` reads `stg_universe` and `stg_prices`; `dim_date` reads
`stg_prices`; `fct_daily_price` reads `stg_prices`, `stg_actions` and `dim_date`,
and a test checks its tickers against `dim_company`. The real picture is in the
dbt docs graph (see the README).

Real build on 2026-12-06: `marts.fct_daily_price` 1,011,496 rows,
`marts.dim_date` 1,203 rows, `marts.dim_company` 975 rows. dbt's summary was
PASS=35, WARN=3, ERROR=0. The three warnings come from tests that are set to
"warn" on purpose: 43 rows where the open or close lies outside [low, high];
10,616 traded stock rows whose reconstructed close is not on the IDX tick grid
(`is_tick_consistent = false`); and 170 stock rows with a daily return above 35%
in size.

What it cannot do yet: no strategies, backtests or signals (later phases), and
no foreign-flow data (postponed, see the README).

## Walk the code

In lineage order. The project is in `transform/`; the Python glue is in
`src/idx_signal/`.

**dbt_project.yml.** Names the project `idx_signal` and sets defaults per folder:
everything under `models/staging` is a `view` in schema `staging`; everything
under `models/marts` is a `table` in schema `marts`. A **materialization** is
how dbt saves a model: a **view** is a stored query (no data copied, re-run
every time you read it), a **table** is the result stored on disk.

**profiles.yml.** Tells dbt how to connect: type `duckdb`, one target `dev`,
4 threads (models that do not depend on each other can run at the same time).
The file path is `{{ env_var('IDX_WAREHOUSE_PATH') }}`: it is read from an
environment variable, so dbt never hard-codes a path. The profile lives inside
`transform/` instead of the usual `~/.dbt`, so the project is self-contained.

**macros/generate_schema_name.sql.** A **macro** is a reusable snippet of
Jinja (the templating language dbt uses inside SQL). By default dbt would call
the schema `main_staging`. This macro overrides that rule: if a model has a
custom schema, use it exactly, so the schemas are plain `staging` and `marts`.

**packages.yml.** Pulls in `dbt_utils` 1.4.2 (a community library of tests and
macros), installed by `dbt deps` into `transform/dbt_packages/` (git-ignored).

**models/staging/_sources.yml.** Declares the three raw tables as dbt
**sources** (`raw.universe`, `raw.prices`, `raw.actions`), which is what
`{{ source('raw', 'prices') }}` refers to. It also sets a freshness rule on
prices: warn if the newest `_loaded_at` is more than 4 days old (a weekend plus
one day). (Freshness is only checked by `dbt source freshness`, not by
`dbt build`.)

**stg_universe.sql.** One row per ticker, from the **latest universe load only**
(`max(load_date)`). Casts the all-NULL `sector` to a string (`dbt.type_string()`), converts
`delisted_on` from timestamp to `date`, and turns blank `board` values into NULL
with `nullif(trim(board), '')` (BWPT and MBMA had an empty board). Tests: ticker
is unique and not null.

**stg_prices.sql.** One row per (ticker, date). Raw can hold the same day once
per load, so the model ranks the copies with a **window function**:
`row_number() over (partition by ticker, date order by load_date desc, _loaded_at desc)`.
A window function does a calculation across a group of rows (here, the rows with
the same ticker and date) without collapsing them into one row, the way
`GROUP BY` would. `row_number` numbers them 1, 2, 3... newest first, and
`where row_num = 1` keeps the newest. It also casts `volume` to a big integer
(`dbt.type_bigint()`) and adds `is_index` (`ticker = 'IHSG'`) so later models can
tell the index from stocks. **Assumption:** every load is one full-history
download per ticker (what `idx backfill-prices` does). Yahoo adjusts prices from
the day you download, so two loads can use different adjustment bases. If a
later load re-fetched only the recent days of a ticker, newest-load-wins would
mix the two bases: older rows would be adjusted twice or not at all, and returns
would jump at the load boundary. Harmless today (one load). In Phase 3, after
any new action for a ticker, re-download its full history, or dedup per ticker
by its latest load.
Tests: (ticker, date) is unique, and ticker, date, close and volume are never
null.

**stg_actions.sql.** The same newest-load-wins pattern for dividends and splits,
one row per (ticker, date), keeping `dividend` and `split_ratio`. Test: (ticker,
date) is unique.

**dim_date.sql.** The trading calendar. A trading day is any date where the
IHSG index has a price row (whatever its volume), so weekends and holidays are
absent, and the one zero-volume day (2022-05-11) still counts. It uses window
functions again: `row_number() over (order by date)` gives `trading_day_index`
(1, 2, 3...), and `lag(date)` / `lead(date)` give the previous and next trading
date. It adds `year`, `month`, `quarter`, and `is_month_end_trading_day` (true
when the next trading day is in another month). On the last loaded day there is
no next day yet, so we cannot know and the flag is NULL, not true: the real
data has 60 month ends plus one NULL. Tests: date and
index are unique and not null.

**dim_company.sql.** One row per ticker in the universe. It left-joins a
per-ticker summary of `stg_prices`: first and last price date, `last_trade_date`
(the latest date with `volume > 0`), and `trading_days_with_volume`. It adds
`is_delisted`, `is_special_monitoring` (board is "Pemantauan Khusus", IDX's
special-monitoring board) and `has_prices`. A **left join** keeps every row from
the left table even with no match, so tickers with no prices (58 of 975) stay,
with NULL dates, a count of 0 and `has_prices = false`. IHSG is not here: it is
an index, not a company. Tests: ticker unique and not null; board must be one of
four known values, at warn level.

**fct_daily_price.sql.** The main table, built in steps (CTEs, the named
`with ... as (...)` blocks):

1. `prices` reads `stg_prices`; `splits` reads `stg_actions` where
   `split_ratio > 0` (yfinance uses 0 for "no event").
2. `prices_with_split` left-joins the split of the same day and stores
   `ln_ratio`, the natural logarithm of the ratio (0 when no split).
3. `with_factor` computes `split_factor_after`: the product of this ticker's
   split ratios for splits strictly after this row's date. Because a product of
   numbers is `exp` of the sum of their logs, it does
   `round(exp(coalesce(sum(ln_ratio) over (partition by ticker order by date rows between 1 following and unbounded following), 0)), 6)`.
   The rounding removes float noise: `exp(ln(20))` is 19.999999999999996.
4. `with_adjustment` computes `adj_factor = adj_close / nullif(close, 0)`.
5. The final `select` outputs Yahoo's `open/high/low/close/volume` unchanged,
   plus `value_traded = close * volume` and `has_trade = volume > 0`; the
   reconstructed prices `open_traded`, `high_traded`, `low_traded`,
   `close_traded` (price times `split_factor_after`, rounded to 2 decimals),
   `volume_traded` (volume divided by it, rounded to whole shares) and
   `is_tick_consistent` (is `close_traded` a whole number of IDX ticks?);
   the dividend-adjusted `adj_open`, `adj_high`, `adj_low` (price times
   `adj_factor`) and Yahoo's `adj_close`; and `return_1d`
   (`adj_close / lag(adj_close) - 1` within each ticker). It joins `dim_date` to
   attach `trading_day_index`.

   Tests: (ticker, date) unique; `high >= low`; `close > 0`; `volume >= 0`;
   `adj_factor <= 1.0001`; every date exists in `dim_date`; every stock ticker
   exists in `dim_company` (the index is excluded with `where: "not is_index"`);
   and, at warn level, open and close lie within [low, high], stock rows with
   trades have `is_tick_consistent = true`, and stock returns stay within 35%.
   A separate test file, `transform/tests/assert_split_has_price_row.sql`
   (error level), fails if a split has no price row for the same ticker and
   date, because the join would then silently ignore that split.

**transform.py.** `run_dbt(args)` sets `IDX_WAREHOUSE_PATH` from
`config.warehouse_path()` (so `IDX_DATA_DIR` still works), then runs dbt
in-process through dbt's `dbtRunner`, adding `--project-dir` and `--profiles-dir`
pointing at `transform/`. It returns True if dbt succeeded. `ensure_packages()`
runs `dbt deps` only if `transform/dbt_packages/dbt_utils` is missing.

**cli.py, the `transform` command.** `idx transform [--select X]`: opens the
warehouse, recreates the raw views, and **closes the connection before dbt
starts** (DuckDB allows one writer process on a file). If `raw.universe` or
`raw.prices` is missing it prints "No raw data found" and exits with code 1.
Because `raw.actions` only exists once some ticker has a dividend or split, it
creates an empty one (right columns, no rows) when missing, so dbt does not
crash. Then it calls `ensure_packages()` (if that fails, e.g. offline, it prints
a one-line error and exits with code 1) and `dbt build` (models and tests
together, in dependency order), and exits with code 1 if anything failed.

## Why these choices

Each is paired with the alternative it beat.

**dbt, not Python scripts.** The work is SQL on tables, and dbt gives for free
what scripts would have to rebuild by hand: run order from `ref()`, tests next
to the model, descriptions for every column, and a lineage graph. The
alternative, pandas scripts, hides the logic in code, needs hand-written order,
and gives no graph. dbt is also widely used by data teams, so it is worth
knowing.

**Views for staging, tables for marts.** Staging models are cheap, light
cleaning, and nobody should query them directly, so a view (no stored copy) is
enough and is never out of date. Marts are what later phases query many times,
and `fct_daily_price` runs window functions over a million rows, so it is stored
once as a table: reads are then fast. Cost: marts must be rebuilt with
`idx transform` when raw changes.

**Deduplicating to the latest load.** Raw keeps every download (Phase 1 design),
so a day can appear several times. Rule: the newest `load_date` wins, ties
broken by `_loaded_at`. Reason: a later download is the best information
(Yahoo may have corrected a number). The alternative, averaging or keeping all
copies, would double-count rows. For prices and actions this is done per
(ticker, date), so a partial later run does not delete older rows of other
tickers. The universe is different: it takes the whole latest load, so tickers
that left the list drop out of the current universe.

**Yahoo's close is not the traded price.** Real-data facts: Yahoo's
open/high/low/close are already adjusted for splits. BMRI had a 2:1 split on
2023-04-04, yet its close is continuous across it (5162.5, 5262.5, 5200).
RDTX shows prices like 643.75 before its 20:1 split on 2026-11-24, which
cannot exist on IDX, where prices move in fixed steps (ticks). So `close` is a
good series for returns, but it is not the price you could have paid, and a
backtest that models IDX tick sizes or lot sizes needs the real printed price.
That is why the fact table keeps Yahoo's columns and adds `*_traded` columns.

**`*_traded` is a reconstruction, not the printed price.** Multiplying by the
recorded splits gives the real price only when every adjustment Yahoo made is a
recorded split. Yahoo also adjusts for events that are not in our actions data,
such as rights issues, so some prices are still impossible on IDX: MAYA 391.1987,
PANR 203.4557, BMAS 542.726. And PPGL's 5-for-3 "split" on 2026-11-03 seems never
to have been applied by Yahoo's old prices, so PPGL's earlier `close_traded` is
invented. We rounded the traded prices to 2 decimals (and the factor to 6) to
remove float noise, but rounding cannot repair these. So `is_tick_consistent`
checks the reconstructed close against the IDX tick grid for its price band
(below 200: Rp1; 200 to below 500: Rp2; 500 to below 2,000: Rp5; 2,000 to below
5,000: Rp10; 5,000 and above: Rp25). It is true when the close is a whole number
of ticks, false when it cannot have printed, and NULL for the IHSG index. A warn
test counts the false rows among stock days with trades: 10,616 of 947,563 in the
real data. Tick-consistent does not prove a price is right, but tick-inconsistent
proves it is wrong.

**Repairing prices Yahoo adjusted wrongly** (added December 2026). After a rights
issue or a split every earlier price should be rescaled. For some stocks Yahoo
rescales only the last few days, or nothing, and the history then shows a crash that
never happened, up to -95% in one day. The seed `transform/seeds/price_corrections.csv`
lists 42 repairs for 31 stocks and `stg_prices` applies them.

- **How a factor is known.** One factor puts every price of the faulty days back on
  the tick grid. Whether the rights issue went through or was postponed follows from
  the next day: only one of the two readings stays within that day's price limits.
  Three small cases (at most 11%) fit both readings and are left alone. One factor is
  an estimate, and the list says so.
- **Why it cannot be applied twice.** Each repair names the impossible move that
  Yahoo shows (`check_date`, `check_ratio`). If Yahoo repairs its history, the move is
  gone and the repair switches itself off.
- **What it does not give.** The rows before a rights issue are rescaled, as Yahoo does
  elsewhere, so their `*_traded` prices are no longer the printed ones:
  `is_tick_consistent` is false on 26,520 rows instead of 10,616. Returns and
  indicators are right; lots and limits on those old days are close, not exact.
- **New cases.** `warn_impossible_price_move` counts one-day moves beyond IDX's limits:
  32 before the repairs, 5 after. The daily job also reloads a stock's full history
  when a close we already hold has changed at Yahoo, because a rights issue is not
  recorded as an action.

**The split-factor window, worked through with BMRI.** To undo Yahoo's split
adjustment, multiply each old price by all splits that happened *after* it.
Rows on and after the split date are already in post-split terms, so the split
day itself needs no change. BMRI has one split, ratio 2.0, on 2023-04-04:

| date | ln_ratio | sum of ln_ratio on later rows | factor | close | close_traded |
|---|---|---|---|---|---|
| 2023-03-31 | 0 | ln 2 | 2.0 | 5162.5 | 10325.0 |
| 2023-04-03 | 0 | ln 2 | 2.0 | 5262.5 | 10525.0 |
| 2023-04-04 | ln 2 | 0 (no later splits) | 1.0 | 5200.0 | 5200.0 |

So `close_traded` on 2023-04-03 is 5262.5 x 2.0 = 10525.0: the price that
printed that day before the 2:1 split. The frame `rows between 1 following and
unbounded following` means "all rows after this one, in date order". With no
rows after (a ticker's last day) the sum is NULL, so `coalesce(..., 0)` turns it
into 0, and `exp(0) = 1`. We use logs because SQL has no "product over a
window" function, but `exp(sum(ln(x)))` equals the product. Two splits of 0.5
and 4.0 give 0.5 x 4.0 = 2.0 for the days before both. Odd ratios such as MEGA
1.744 or SPMA 1.13 are Yahoo encoding rights issues or stock dividends as
splits; we use them as given. Ratios below 1 (BBRM 0.667, NETV 0.5) are reverse
splits.

**Dividends live only in `adj_close`.** Yahoo's `close` ignores dividends, but
`adj_close` is also adjusted for them (and for splits). So
`adj_factor = adj_close / close` is the dividend factor: always 1 or a little
below (a test requires `<= 1.0001`). Multiplying open/high/low by it gives
dividend-adjusted prices. `return_1d` uses `adj_close`, so it is a total return
(price change plus dividends), which is what a backtest should earn. We cannot
pull the dividends out separately from `adj_close` alone; we only have the
combined factor.

**`value_traded` is the safe liquidity measure.** `close * volume` is rupiah
changing hands. Under a split, Yahoo scales price down and volume up by the same
ratio, so the product does not change. Anything built on `volume` alone or on
`close` alone would jump at a split. That is why `value_traded` is the column
for "is this stock liquid enough to trade". (`volume_traded` assumes Yahoo
adjusts volume exactly inversely to price; `value_traded` does not depend on
that assumption.)

**Zero-volume rows are kept, but flagged.** About 62,700 rows have volume 0,
open = close and high = low: Yahoo pads suspended stocks. Deleting them would
make dates vanish and returns jump across the gap; keeping them unflagged would
make a suspended stock look like it trades. So we keep them and add `has_trade`.
Their `adj_close` is usually flat, so `return_1d` is usually 0, but not always:
53 padding rows have a non-zero return (the first padding day can carry a big
move, e.g. FISH on 2025-09-01 is -90%), and 38 are NULL because they are a
ticker's first row. This is also why `dim_company` has `last_trade_date` next to
`last_price_date`.

**Portable SQL.** Phase 3 may run on a different database (the plan was
BigQuery; production is now MotherDuck, which is DuckDB). So the models use
only standard SQL: `cast(x as type)` instead of DuckDB's `::`,
window functions, `ln`/`exp`, dbt's cross-database type macros (`dbt.type_string()`, `dbt.type_bigint()`), and
none of DuckDB's special features (`qualify`, `arg_max`, list functions,
`select * exclude`, `date_part('dow')`, whose day numbering differs by
engine). Cost: sometimes a longer query than DuckDB's shortcut. Benefit: no
rewrite of the models later. One trap: `dbt.type_float()` is not the portable
choice for a double. On DuckDB it is a 4-byte REAL (it turned PPGL's split
factor into 1.6666666269302368), while on BigQuery it is FLOAT64. So the
models do not cast `split_ratio` at all: it is already a double.

**Warn-level versus error-level tests.** An error test stops the build: use it
for things that mean the data is broken and downstream results would be wrong
(`high >= low`, `close > 0`, uniqueness, `adj_factor <= 1.0001`). A warn test
reports but lets the build finish: use it for things that are real but rare or
outside our control. The open/close-within-[low, high] check fails on 43 of 1.01
million rows, a Yahoo glitch (e.g. AGAR on 2021-12-08 has a high of 336 below
its open of 340), so it warns; blocking every build for 43 known rows would
be useless. The accepted-values check on `board` is warn too, because IDX may
add a board. Two more warn tests count suspicious rows without blocking: stock
rows with a daily return above 35% in size (170 today; beyond IDX's
auto-reject limits, so probably data problems), and `is_tick_consistent = false`
rows. A split with no price row is an error: it would silently break every
earlier price of that ticker.

## Try it

Run each in Python against the real warehouse. Replace the SQL text as you
like:

```
uv run python -c "import duckdb; con = duckdb.connect('data/warehouse.duckdb', read_only=True); print(con.sql('''PUT SQL HERE'''))"
```

(or paste the SQL into `duckdb -readonly data/warehouse.duckdb`). Open the file
read-only: a read-write session locks it and `idx transform` would fail until
you close it. You query `marts`, so there is no need to filter to the latest
`load_date` as in Phase 1.

Output below is from the real build of 2026-12-06. If you re-run the backfill
and transform later, numbers will differ.

### 1. BMRI around its split: `close` against `close_traded`

```sql
SELECT date, close, split_factor_after, close_traded
FROM marts.fct_daily_price
WHERE ticker = 'BMRI'
  AND date BETWEEN DATE '2023-03-30' AND DATE '2023-04-06'
ORDER BY date;
```

```
 date        close   split_factor_after  close_traded
 2023-03-30  5112.5                 2.0       10225.0
 2023-03-31  5162.5                 2.0       10325.0
 2023-04-03  5262.5                 2.0       10525.0
 2023-04-04  5200.0                 1.0        5200.0
 2023-04-05  5225.0                 1.0        5225.0
 2023-04-06  5175.0                 1.0        5175.0
```

How to read: `close` is smooth across the split; `close_traded` is what the
market really showed, and it halves on 2023-04-04. The factor of 2.0 stops on
the split day itself.

### 2. Top 10 by 2025 average `value_traded`, trading days only

```sql
SELECT ticker,
       round(avg(value_traded) / 1e9, 1) AS avg_daily_value_bn_idr,
       count(*) AS trading_days
FROM marts.fct_daily_price
WHERE NOT is_index
  AND has_trade
  AND date >= DATE '2025-01-01' AND date < DATE '2026-01-01'
GROUP BY ticker
ORDER BY avg(value_traded) DESC
LIMIT 10;
```

```
 ticker  avg_daily_value_bn_idr  trading_days
 BBCA                    1099.1           236
 BBRI                     918.2           236
 BMRI                     843.2           236
 BUMI                     553.8           236
 CDIA                     491.8           118
 BRMS                     443.0           236
 ANTM                     429.7           236
 SUPA                     369.3             8
 PTRO                     355.2           235
 BRPT                     334.6           236
```

How to read: value in billions of rupiah. Compare with Phase 1's query 2: this
one filters `has_trade`, so zero-volume padding days no longer count as days or
drag the average down. CDIA's average rises (479.6 to 491.8) because 3 of its
121 rows were padding, and PTRO's (353.7 to 355.2) because one was. CDIA and
SUPA were listed part-way through 2025, so `trading_days` is small: be careful
averaging short histories.

### 3. Stocks that stopped trading (last trade more than 30 trading days ago)

```sql
WITH last_day AS (
  SELECT max(trading_day_index) AS last_index FROM marts.dim_date
)
SELECT c.ticker, c.last_price_date, c.last_trade_date,
       l.last_index - d.trading_day_index AS trading_days_since_trade
FROM marts.dim_company AS c
CROSS JOIN last_day AS l
INNER JOIN marts.dim_date AS d ON c.last_trade_date = d.date
WHERE l.last_index - d.trading_day_index > 30
ORDER BY trading_days_since_trade, c.ticker
LIMIT 10;
```

```
 ticker  last_price_date  last_trade_date  trading_days_since_trade
 TRUK    2026-12-04       2026-10-21                 32
 BIKE    2026-12-04       2026-10-19                 34
 IGAR    2026-12-04       2026-10-15                 36
 PTPP    2026-12-04       2026-10-02                 45
 IPAC    2026-12-04       2026-09-10                 61
 ADHI    2026-12-04       2026-08-21                 74
 COAL    2026-12-04       2026-08-12                 80
 LCKM    2026-12-04       2026-07-29                 90
 ABBA    2026-12-04       2026-06-30                111
 BATA    2026-12-04       2026-06-30                111
```

There are 74 such tickers in all; this is the 10 closest to the cutoff.
How to read: `dim_date.trading_day_index` makes "N trading days ago" a simple
subtraction, with no weekend or holiday logic. Every one shown has
`last_price_date` equal to the last calendar date, because Yahoo keeps padding
them: this is why `last_price_date` cannot tell you whether a stock still
trades. The inner join drops tickers that never traded (`last_trade_date` is
NULL).

### 4. The 43 glitch rows from the warn test

```sql
SELECT ticker, date, open, high, low, close, volume
FROM marts.fct_daily_price
WHERE NOT (low <= close AND close <= high AND low <= open AND open <= high)
ORDER BY ticker, date
LIMIT 10;
```

```
 ticker  date        open       high       low        close      volume
 AGAR    2021-12-08  340.0      336.0      330.0      330.0         3100
 AGRS    2021-12-08  171.2713   187.5373   177.0122   178.9259  30449731
 AMIN    2022-12-30  106.0      108.0      106.0      105.0         3400
 AYLS    2021-12-09  214.0      238.0      218.0      224.0     35968700
 BATA    2022-11-22  515.0      515.0      515.0      520.0         1300
 BAYU    2023-01-02  1000.0     1000.0     980.0      1050.0        2500
 BAYU    2023-02-15  970.0      970.0      950.0      980.0        14300
 BBHI    2021-12-08  3915.8625  4503.2422  4195.5669  4293.4639  9993583
 BISI    2022-12-30  1565.0     1590.0     1560.0      1600.0       16900
 BRMS    2021-12-08  104.8848   110.4540   106.7412   108.5976 443031850
```

(Decimals shortened to 4 places for display; the real output has full
precision. This is the first 10 of 43; the count query
`SELECT count(*) ... WHERE NOT (...)` returns 43, matching dbt's warning.)
How to read: in each row the open or close sits outside the day's low-to-high
range (AGAR's high of 336 is below its open of 340; BATA closes at 520 above its
high of 515). They are Yahoo's glitches, not ours, so the test warns instead of
failing.

### 5. IHSG yearly return, compounded from `return_1d`

```sql
SELECT year,
       round((exp(sum(ln(1 + return_1d))) - 1) * 100, 1) AS return_pct,
       count(*) AS days
FROM marts.fct_daily_price AS f
INNER JOIN marts.dim_date USING (date)
WHERE f.ticker = 'IHSG' AND return_1d IS NOT NULL
GROUP BY year
ORDER BY year;
```

```
 year  return_pct  days
 2021        1.1    21
 2022        4.1   246
 2023        6.2   239
 2024       -2.7   237
 2025       22.1   236
 2026      -37.4   223
```

How to read: daily returns are chained by multiplying (1 + r) over the year,
done with `exp(sum(ln(...)))` because SQL has no product aggregate. These
differ from Phase 1's first-close-to-last-close query (2025: 20.7 there, 22.1
here) because chaining also counts the move from the previous year's last close
to this year's first close, which first-to-last misses. 2021 is only December
and 2026 stops at 2026-12-04; 2021 has 21 days because the first row of each
ticker has no return (NULL).

## Notes for Phase 4

The backtester must not trust `close_traded` blindly. Use only rows with
`is_tick_consistent = true`, or snap prices to the tick grid before simulating
fills. Also keep `value_traded` (liquidity) and `has_trade` (no trade on padding
days) in the universe filter, and treat any stock-day return above 35% in size
as suspect.

## Interview questions

1. **What is dbt and what does it do in this project?** It runs SQL models in
   dependency order (from `ref()`), saves them as views or tables, runs tests,
   and generates documentation and a lineage graph. Here it turns the raw views
   into three staging views and three marts tables.

2. **What is the difference between staging and marts, and between a view and a
   table?** Staging does light cleaning of one raw table (a view: a stored
   query, nothing copied). Marts are the finished fact and dimension tables
   later phases read (a table: stored results, fast to read, rebuilt on
   demand).

3. **How do you deduplicate rows from several loads?** `row_number() over
   (partition by ticker, date order by load_date desc, _loaded_at desc)`, then
   keep row 1: the newest load wins. A window function numbers rows inside each
   group without collapsing them.

4. **Why is Yahoo's `close` not the traded price, and how did you fix it?**
   Yahoo adjusts open/high/low/close for splits, so old prices are shown divided
   by the split ratio (BMRI's close is continuous across its 2:1 split; RDTX
   shows impossible 643.75). I multiply by `split_factor_after`, the product of
   the split ratios after each date, to get a reconstruction of the price that
   printed (BMRI 2023-04-03: 5262.5 becomes 10525.0). It is exact only when
   every Yahoo adjustment is a recorded split, so `is_tick_consistent` checks
   the result against IDX tick sizes.

5. **Why `exp(sum(ln(x)))` for the split factor?** SQL has no product over a
   window, but the log of a product is the sum of the logs, so
   `exp(sum(ln(ratio)))` equals the product. Days with no split use ln = 0
   (a ratio of 1), and the days after the last split get NULL, which becomes 0
   (factor 1).

6. **Why is `value_traded` the safe liquidity measure?** `close * volume` is
   unchanged by a split, because price and volume are scaled in opposite
   directions by the same ratio. Price or volume alone would jump at a split.

7. **How do you treat Yahoo's zero-volume rows?** They are padding for suspended
   stocks (about 62,700 rows). I keep them so the calendar has no holes, flag
   them with `has_trade = false`, and use `last_trade_date` (not
   `last_price_date`) to tell if a stock still trades. `return_1d` is usually 0 on them.

8. **Which tests error and which only warn, and why?** Structural tests
   (uniqueness, not null, `high >= low`, `close > 0`, `adj_factor <= 1.0001`,
   foreign-key style `relationships`) stop the build because downstream results
   would be wrong. The open/close-within-[low, high] check only warns because 43
   rows of Yahoo glitch are real but beyond our control; blocking the build on
   them would not help. The accepted board values warn too, since IDX can add a
   board.
