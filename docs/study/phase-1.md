# Phase 1 study guide: collecting the data

Written for you, the owner, to read before an interview. Jargon is explained
the first time it appears.

## What we built

A small pipeline that collects Indonesian stock data and saves it safely:

1. A **universe**: the list of every stock ticker we care about, including
   companies that were delisted (removed from the exchange).
2. **Prices**: daily open/high/low/close/volume for each ticker, plus the IHSG
   index (the Jakarta Composite Index, Yahoo symbol `^JKSE`), from 2021-12-01.
   Also **corporate actions**: dividends and stock splits.
3. A **warehouse**: a DuckDB database file with SQL views, so you can ask
   questions in SQL.
4. A **coverage report** that tells us honestly which tickers have no prices.

Data flows one way: sources, then raw Parquet files, then DuckDB views.
Parquet is a compact column-based file format that pandas and DuckDB both read
fast. "Raw" means saved as fetched, with no cleaning (cleaning is phase 2).

What it cannot do yet: the IDX website blocks scripts, so the ticker list was
downloaded by hand, and foreign-flow data is postponed (see the README's known
limitations).

## Walk the code

Modules are listed in data-flow order. All live in `src/idx_signal/`.

**config.py.** Every tunable setting in one place: the backfill start
(2021-12-01), the timezone (`Asia/Jakarta`), the honest User-Agent
(`idx-signal/0.1 (personal research project)`), the politeness limits (1 s
between IDX requests, 2 s between Yahoo batches, batches of 50, at most 3
retries), and the folder paths. The paths are functions, not constants, and
read the `IDX_DATA_DIR` environment variable when called, so tests can point
the code at a temporary folder.

**storage.py.** One job: `write_raw(df, source, partition, name)` saves a table
as `data/raw/<source>/<partition>/<name>.parquet`, where the partition is a
folder like `load_date=2026-12-06`. It adds a `_loaded_at` timestamp column,
writes to a `.tmp` file first, then renames it into place with `os.replace`.
The rename is atomic (all or nothing), so a crash cannot leave a half-written
file that looks valid. Writing the same source/partition/name again replaces
that one file: that is what makes reruns safe. `raw_exists` lets callers skip
work already done.

**http.py.** `polite_get(url)` for IDX endpoints. It sends the honest
User-Agent, waits at least 1 s between requests, and retries connection errors
and 5xx server errors with 2, 4, 8 second pauses (a 4xx like 404 is not
retried; it will not fix itself). If the answer is HTTP 403, or a 200 that is
not JSON (a bot-challenge page), it raises `SourceBlocked` and stops. It never
disguises itself as a browser. The `sleep` function is a parameter so tests run
instantly.

**universe.py.** Builds the ticker list. Pieces: `load_daftar_saham` reads the
hand-downloaded IDX Excel (it parses Indonesian dates like "09 Des 1997" and
fails loudly on an unknown month rather than guess); `load_seed_companies`
reads `seeds/companies.csv`; `load_delisted` reads `seeds/delisted.csv`;
`build_universe` unions listed and delisted, keeps only tickers matching
`^[A-Z]{4}$` (so warrants like `XXXX-W` and rights are dropped), and sorts.
`refresh_universe` is the entry point: it tries the IDX API first, and on
`SourceBlocked` logs a warning and falls back to the seed. The result is saved
as raw `universe`. Today the API is always blocked, so the seed is always used.
The code that parses the API response is untested against real data: its field
names are unverified guesses (see `docs/sources.md`).

**prices.py.** Downloads prices with the `yfinance` library (Yahoo Finance).
Tickers become Yahoo symbols (`BBCA` becomes `BBCA.JK`); IHSG is added as
`^JKSE`. Tickers are processed in batches of 50 with a 2 s pause. Yahoo returns
one wide table per batch; `reshape_download` turns it into tidy per-ticker
tables (long format: one row per ticker per day) and separates dividends and
splits into an actions table. Tickers with no usable rows are reported as
"empty" and get no file. `_write_batch` writes each ticker's actions file
first and its prices file last (see "Why these choices"). `backfill_prices`
skips tickers whose prices file already exists, which is what makes it
resumable. Dates: Yahoo's timestamps are midnight Jakarta time; the code takes
the calendar date as-is, because converting to UTC first would shift every
date back one day.

**warehouse.py.** `create_raw_views` makes one DuckDB view per source folder
that has files: `raw.universe`, `raw.prices`, `raw.actions`. A view is a saved
query; the database stores no data, it reads the Parquet files each time.
`hive_partitioning` turns the `load_date=...` folder name into a real
`load_date` column; `union_by_name` combines files even if their columns
differ; `CREATE OR REPLACE` makes it safe to rerun. Sources with no files get
no view, because DuckDB errors on an empty file pattern.

**coverage.py.** One SQL query takes the latest universe load and left-joins
each ticker's price stats (first date, last date, row count). `summary` counts
tickers, tickers with prices, delisted tickers, and delisted tickers with
prices. That last number is the survivorship-bias measure.

**cli.py.** The `idx` command (built with Typer). Each command is a thin
wrapper: `universe`, `backfill-prices` (options `--start`, `--end`,
`--load-date`), `init-warehouse`, `coverage`. "Today" always means today in
Jakarta, via `_today()`. `backfill-prices` reads the tickers from the latest
universe in the warehouse, so you must run `idx universe` first, and it prints
the `load_date` it used so you can resume.

## Why these choices

Each is paired with the alternative it beat.

**Raw append-only Parquet, not inserting into tables.** Raw files are written
once and never edited, so if a later cleaning step has a bug, you fix it and
rebuild from the untouched originals, without re-downloading (and Yahoo may
not return the same numbers tomorrow). Inserting straight into database
tables would mix fetching and cleaning, and a bad insert is hard to undo.

**Views, not copies.** The DuckDB file holds no data, so there is one source
of truth (the Parquet files). Copying into tables would double the storage and
create a second version that can drift out of date. Cost: queries read files
each time, which is fine at this size (about a million rows).

**Idempotent, resumable backfill.** Idempotent means running something twice
gives the same result as running it once. Writes replace the same file, and
finished tickers are skipped. The alternative is a job that must succeed in one
go: with 900+ tickers and a flaky network, that would force starting over after
every failure.

**A seed fallback, not evading bot protection.** IDX returns 403 to scripts. We
could fake browser headers or rotate IPs, but that breaks the site's rules,
could get the owner blocked, and is fragile. Instead the code stops, says so,
and uses a stock list the owner downloaded by hand as a normal user.

**Excluding warrants and rights.** Instruments like `-W` warrants or rights
are not shares of the company and behave very differently (they expire). Mixing
them in would pollute price statistics and backtests. The `^[A-Z]{4}$` rule
keeps only ordinary stock codes.

**Survivorship bias, and why delisted stocks matter.** If you test strategies
only on stocks that exist today, you silently exclude the ones that failed,
and results look better than reality. So the universe includes delisted
companies. But Yahoo has no history for most of them: only 1 of our 32
delisted tickers has prices. The coverage report exists to make this visible
instead of hiding it, and backtest results must carry this caveat.

## Try it

Run each in Python against the real warehouse. Replace the SQL text as you
like:

```
uv run python -c "import duckdb; con = duckdb.connect('data/warehouse.duckdb', read_only=True); print(con.sql('''PUT SQL HERE'''))"
```

(or paste the SQL into `duckdb data/warehouse.duckdb` if you have the DuckDB
command line). Output below is from the real run of 2026-12-06 (shortened to
the first rows). If you re-run the backfill later, numbers will differ.

### 1. IHSG yearly change

```sql
WITH yearly AS (
  SELECT year(date) AS year,
         arg_min(close, date) AS first_close,
         arg_max(close, date) AS last_close
  FROM raw.prices
  WHERE ticker = 'IHSG'
  GROUP BY year(date)
)
SELECT year,
       round(first_close, 1) AS first_close,
       round(last_close, 1)  AS last_close,
       round((last_close / first_close - 1) * 100, 1) AS pct_change
FROM yearly
ORDER BY year;
```

```
 year  first_close  last_close  pct_change
 2021       6507.7      6581.5         1.1
 2022       6665.3      6850.6         2.8
 2023       6851.0      7272.8         6.2
 2024       7323.6      7079.9        -3.3
 2025       7163.2      8646.9        20.7
 2026       8748.1      5410.7       -38.2
```

How to read: `arg_min(close, date)` means "the close on the earliest date".
This is first close of the year to last close, so it misses the move on the
first day. 2021 is only December and 2026 stops at 2026-12-04 (partial years).

### 2. Top 10 by average daily value traded in 2025

```sql
SELECT ticker,
       round(avg(close * volume) / 1e9, 1) AS avg_daily_value_bn_idr,
       count(*) AS trading_days
FROM raw.prices
WHERE ticker <> 'IHSG'
  AND date >= DATE '2025-01-01' AND date < DATE '2026-01-01'
GROUP BY ticker
ORDER BY avg(close * volume) DESC
LIMIT 10;
```

```
ticker  avg_daily_value_bn_idr  trading_days
  BBCA                  1099.1           236
  BBRI                   918.2           236
  BMRI                   843.2           236
  BUMI                   553.8           236
  CDIA                   479.6           121
  BRMS                   443.0           236
  ANTM                   429.7           236
  SUPA                   369.3             8
  PTRO                   353.7           236
  BRPT                   334.6           236
```

How to read: value traded = price times shares traded, in billions of rupiah.
It is a rough liquidity measure (it uses the close price, not each trade's
price). Note `trading_days`: CDIA and SUPA were listed part-way through 2025,
so their averages cover few days. SUPA's 8 days is a warning about averaging
over short histories.

### 3. Tickers with a split

```sql
SELECT ticker, date, split_ratio
FROM raw.actions
WHERE split_ratio <> 0
ORDER BY date
LIMIT 10;
```

```
ticker       date  split_ratio
  AMOR 2021-12-08     2.000000
  MTDL 2022-01-03     5.000000
  AKRA 2022-01-12     5.000000
  BPFI 2022-02-02     1.500000
  BBRM 2022-02-18     0.666667
  MEGA 2022-03-10     1.744113
  SILO 2022-04-08     8.000000
  HRUM 2022-06-02     5.000000
  SPMA 2022-06-15     1.130000
  HOMI 2022-06-20     2.000000
```

How to read: a 5.0 ratio is a 5-for-1 split (one share becomes five, so the
price falls to a fifth). A ratio below 1 (BBRM, 0.67) is a reverse split. Odd
values like 1.744113 (MEGA) or 1.13 are probably adjustments Yahoo records for
other events (such as rights issues), and are worth checking in phase 2. This
is why `close` and `adj_close` both exist.

### 4. Delisted tickers without prices

```sql
WITH latest AS (
  SELECT ticker, name, delisted_on
  FROM raw.universe
  WHERE CAST(load_date AS DATE) =
        (SELECT max(CAST(load_date AS DATE)) FROM raw.universe)
)
SELECT ticker, name, delisted_on
FROM latest
WHERE delisted_on IS NOT NULL
  AND ticker NOT IN (SELECT DISTINCT ticker FROM raw.prices)
ORDER BY delisted_on, ticker
LIMIT 10;
```

```
ticker                                   name delisted_on
  RMBA PT Bentoel Internasional Investama Tbk  2024-01-16
  FREN               PT Smartfren Telecom Tbk  2025-04-17
  FORZ            PT Forza Land Indonesia Tbk  2025-07-21
  HDTX          PT Panasia Indo Resources Tbk  2025-07-21
  JKSW       PT Jakarta Kyoei Steel Works Tbk  2025-07-21
  KPAL                PT Steadfast Marine Tbk  2025-07-21
  KPAS              PT Cottonindo Ariesta Tbk  2025-07-21
  KRAH                   PT Grand Kartech Tbk  2025-07-21
  MAMI             PT Mas Murni Indonesia Tbk  2025-07-21
  MYRX            PT Hanson International Tbk  2025-07-21
```

How to read: 31 rows in total (remove `LIMIT` to see all). The one delisted
ticker that does have prices is TELE (delisted 2026-11-10 in our seed, but
Yahoo has prices up to 2026-12-04). I did not investigate why; it may be that
the code was reused or the date is wrong. Worth checking before trusting it.

### 5. Listed stocks Yahoo has no price data for

```sql
WITH latest AS (
  SELECT ticker, name, board
  FROM raw.universe
  WHERE CAST(load_date AS DATE) =
        (SELECT max(CAST(load_date AS DATE)) FROM raw.universe)
    AND delisted_on IS NULL
)
SELECT l.ticker, l.name, l.board
FROM latest AS l
LEFT JOIN (SELECT DISTINCT ticker FROM raw.prices) AS p
       ON p.ticker = l.ticker
WHERE p.ticker IS NULL
ORDER BY l.ticker
LIMIT 10;
```

```
ticker                           name             board
  ARMY        Armidian Karyatama Tbk.      Pengembangan
  BTEL            Bakrie Telecom Tbk. Pemantauan Khusus
  CBMF      Cahaya Bintang Medan Tbk.      Pengembangan
  CPRI  Capri Nusa Satu Properti Tbk.      Pengembangan
  ETWA        Eterindo Wahanatama Tbk Pemantauan Khusus
  GAMA Aksara Global Development Tbk.      Pengembangan
  HKMU           HK Metals Utama Tbk. Pemantauan Khusus
  HOME   Hotel Mandarine Regency Tbk.      Pengembangan
  HOTL   Saraswati Griya Lestari Tbk. Pemantauan Khusus
  IIKP        Inti Agri Resources Tbk      Pengembangan
```

How to read: 27 rows in total. This is the left-join-then-filter-for-NULL
pattern (an "anti-join"): keep tickers with no match on the other side. Many
are on the "Pemantauan Khusus" (special monitoring) or "Pengembangan"
(development) boards; the likely reason is long suspension, but that is a
guess.

## Interview questions

**1. What does idempotent mean here, and why does it matter?**
Running a step twice leaves the same result as running it once. `write_raw`
replaces the single file for a (source, partition, name), and the backfill
skips finished tickers. It matters because jobs fail and get re-run; without
idempotence a rerun would duplicate data or need manual cleanup.

**2. Why is raw data append-only and unmodified?**
It is the source of truth. If a cleaning step is wrong, fix the code and
rebuild from raw, with no re-download (the source may have changed or
disappeared). Each file also carries `_loaded_at` so you know when it was
fetched.

**3. How would you resume a failed backfill?**
Run `idx backfill-prices --load-date <original date>`. Files already written
under that date folder are skipped. You must pass the original date because the
default is today (Jakarta), and after midnight it would point at a new, empty
folder and re-download everything. The command prints the date when it
finishes.

**4. Why is the prices file written last for each ticker?**
Resume treats "prices file exists" as "ticker is done". If actions were written
last and the program crashed between the two writes, the ticker would look done
while its actions were missing, and they would be lost silently. With prices
last, a crash leaves no prices file, so the rerun redoes the ticker.

**5. What is survivorship bias and how does it show up here?**
Testing only on stocks that still exist ignores the failures, so returns look
better than they were. Our universe includes 32 delisted tickers, but only 1
has prices (Yahoo drops delisted history), and the delisting list itself is
partial. So backtests on this data are biased upward, and the coverage report
quantifies it.

**6. Why don't you work around IDX's bot protection?**
It goes against the site's apparent intent, is fragile (it breaks when they
change things), and could get the owner blocked or in trouble. The code
identifies itself honestly, treats a 403 or a non-JSON page as "blocked", and
falls back to a file downloaded by hand. A project that needs to be defensible
in an interview should not depend on evasion.

**7. Why does the code care about Jakarta dates versus UTC?**
Yahoo's timestamps are midnight Jakarta time (UTC+7). Converting to UTC before
taking the date would shift every row to the previous day. Likewise, "today"
for the CLI is Jakarta's today, since IDX trading days follow Jakarta time and
a machine in another timezone could be a day off near midnight.

**8. Why DuckDB views instead of copying the data into tables?**
One source of truth: the Parquet files. Nothing to keep in sync, the database
file is tiny and disposable, and `idx init-warehouse` rebuilds it in a second.
The trade-off is that each query reads the files again, which is fast enough at
this data size. Views also pick up new files in the folders automatically.
