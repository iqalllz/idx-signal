# Data sources: recon results (2026-12-06)

Probed with `idx_signal.http.polite_get` only (honest User-Agent, no browser
headers, cookies or workarounds), one request per URL.

## IDX endpoints: BLOCKED

| Probe | URL | Result |
|---|---|---|
| Companies | `https://www.idx.co.id/primary/ListedCompany/GetCompanyProfiles?start=0&length=9999` | HTTP 403 -> `SourceBlocked` |
| Trading summary, recent trading day (Fri 2026-12-04) | `.../primary/TradingSummary/GetStockSummary?date=20261204&start=0&length=9999` | HTTP 403 |
| Saturday (2026-12-05) | same, `date=20261205` | HTTP 403 |
| ~1 year ago (2025-12-05) | same, `date=20251205` | HTTP 403 |
| ~5 years ago (2021-12-01) | same, `date=20211201` | HTTP 403 |

Consequences:
- **Does it work?** No. IDX serves 403 to non-browser clients. Per project
  rules we stop here: the manual-seed fallback applies.
- **How far back does history go?** Unknown (cannot be probed).
- **What a non-trading day returns:** Unknown. The empty fixture is a
  hand-written guess (`data: []`).
- **Field names are UNVERIFIED.** The public web search found no official
  documentation. The names in the fixtures below come from the
  implementer's recollection of the IDX website's JSON, not from a response
  we received. Parsers must treat them as hypotheses until the owner supplies
  a real sample (see "Owner action").

### Hypothesised shapes (unverified)

Both endpoints: `{"draw", "recordsTotal", "recordsFiltered", "data": [ ...rows ]}`.

GetStockSummary row: `StockCode` (ticker), `StockName`, `Date`, `Previous`,
`OpenPrice`, `High`, `Low`, `Close`, `Change`, `Volume` (shares), `Value`
(rupiah), `Frequency`, `ForeignBuy`, `ForeignSell` (believed to be **shares**,
not rupiah; unverified), `NonRegularVolume/Value/Frequency`, `ListedShares`,
`DelistingDate`. The fixtures contain additional fields beyond the ones listed
here; those are equally unverified.

GetCompanyProfiles row: `KodeEmiten` (ticker), `NamaEmiten` (name),
`Sektor` (sector), `PapanPencatatan` (board), `TanggalPencatatan` (listing date,
ISO datetime string).

### Fixtures (all UNVERIFIED, hand-written, 5 rows, invented numbers)
- `tests/fixtures/idx_companies.json`
- `tests/fixtures/idx_trading_summary.json`
- `tests/fixtures/idx_trading_summary_empty.json` (`data: []`)

### Owner action
Download by hand from idx.co.id: the "Daftar Saham" (stock list) export from
the Data Pasar / Statistik pages (Perusahaan Tercatat -> Daftar Saham), in a
browser, and save it as a file in the repo (e.g. `seeds/raw/daftar_saham.xlsx`);
and, if possible, save one real `GetStockSummary` JSON response (e.g. from the
browser's network tab) so field names can be confirmed.
`seeds/companies.csv` currently contains the header row only; no rows were
written from memory.

## yfinance: works for live tickers, not for delisted ones

- `yf.download(['BBCA.JK','TLKM.JK','^JKSE'], 2026-11-23..2026-11-30)`:
  returned 5 trading days of OHLCV (with Adj Close) for all three.
- Delisted `MFIN.JK` (delisted 2025-10-02) and `SRIL.JK` (2026-11-10):
  empty frame ("possibly delisted"). So yfinance has **no history for delisted
  tickers**: any backtest built on it has survivorship bias, which is why
  `seeds/delisted.csv` matters. How far back live tickers go was not probed.

## seeds/delisted.csv

32 rows, every row with a `source_url` seen in this session (news articles):
- RMBA 2024-01-16 (bisnis.com search result; page itself returned 403 to the fetcher, so name/date come from the search snippet).
- FREN 2025-04-17, MFIN 2025-10-02, MASA 2025-10-30 (bisnis.com / BCA Sekuritas; dates confirmed by search results).
- 10 names effective 2025-07-21 (katadata.co.id, read in full). Caveat: MAMI and
  MYRX may be the preferred shares MAMIP/MYRXP rather than the common stock;
  a bisnis headline lists MYRX among the eight, so they are kept.
- 18 names effective 2026-11-10 (bareksa.com, read in full; page is dated April 2026
  and announces the date, so the effective date is taken from the announcement).

Completeness: **partial**. Searched Indonesian news (bisnis, katadata, bareksa,
CNBC Indonesia, kontan) for "BEI delisting" 2023-2026. This list has no rows
between 2021-12-01 and 2023-12 (2022-2023 delistings were not found/read) and
may miss some 2024 ones. (One article mentioned 33 delistings over five years,
but its time window differs from ours, so that figure is not comparable with
the 32 rows here and is not evidence of how many are missing.) Treat the list
as incomplete; IDX's own announcements (idx.co.id, Pengumuman) are the
authoritative source and were not accessible.
Company names were taken from the articles; board/sector not recorded.

## Real backfill results (2026-12-06)

Run with `load_date=2026-12-06`, history from 2021-12-01 to 2026-12-04.
Output of `uv run idx coverage`:

    {'tickers': 975, 'with_prices': 917, 'delisted': 32, 'delisted_with_prices': 1}

- 975 tickers requested: 943 listed (`seeds/companies.csv`) + 32 delisted.
  IHSG (`^JKSE`) is fetched in addition and is not part of the 975.
- 917 tickers have prices; 58 are empty.
- The 58 empty = 31 delisted tickers + 27 listed tickers Yahoo has no data for.
- Only 1 of 32 delisted tickers has prices (TELE), so backtests on this data
  will have survivorship bias.
- IHSG covers 2021-12-01 to 2026-12-04 (1203 trading days).

The 27 listed tickers with no Yahoo data (likely long-suspended; not
investigated further):

    ARMY BTEL CBMF CPRI ETWA GAMA HKMU HOME HOTL IIKP JSKY KBRI MAGP META
    NUSA OCAP POOL POSA PURE RIMO SCPI SIMA SMRU TECH TRAM TRIO WSKT
