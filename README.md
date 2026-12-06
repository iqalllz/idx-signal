# idx-signal

A learning project built around the Indonesian stock market (IDX). The long-term
goal is to backtest many trading strategies on every listed IDX stock under
realistic IDX rules, send daily signals about which strategies triggered on
which stocks, and profile what each company's business really depends on
(commodities, currency, interest rates). It is meant to teach data engineering,
data analysis and data science in one coherent project, and to be explainable
end to end in a job interview. The full design is in
`docs/superpowers/specs/2026-12-06-idx-data-platform-design.md`.

**This is Phase 1: collect.** It gathers the raw data (the list of tickers,
daily prices, dividends and splits) and puts a SQL layer on top. There are no
backtests or signals yet.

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
so running on a new day stores every price row again. Until phase 2 removes the
duplicates, filter to the latest load before you count or average:

```sql
SELECT ... FROM raw.prices
WHERE load_date = (SELECT max(load_date) FROM raw.prices)
```

(`idx coverage` already counts each date once.)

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
or deduplicated: that is phase 2's staging job. The DuckDB file holds no data of its own, only views, so it can
be deleted and rebuilt at any time. Everything under `data/` is git-ignored.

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
- `docs/sources.md`: what was probed, what is blocked, and the real backfill
  results.
