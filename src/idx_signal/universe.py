"""The ticker universe: every IDX stock we may need history for.

The universe includes companies that were delisted. Leaving them out would
make any later backtest look better than reality (survivorship bias), because
only the winners that are still listed would remain.

Two sources for currently listed companies:
- the IDX API (preferred), which IDX currently blocks for scripts (403);
- a manual seed, `seeds/companies.csv`, made from IDX's hand-downloaded
  "Daftar Saham" Excel file.
"""

import logging
import re
from datetime import date
from pathlib import Path

import pandas as pd

from idx_signal.http import SourceBlocked, polite_get
from idx_signal.storage import write_raw

log = logging.getLogger(__name__)

UNIVERSE_COLUMNS = [
    "ticker",
    "name",
    "sector",
    "board",
    "listing_date",
    "delisted_on",
    "source",
]

COMPANIES_URL = (
    "https://www.idx.co.id/primary/ListedCompany/GetCompanyProfiles?start=0&length=9999"
)

# <repo>/seeds, found from this file: <repo>/src/idx_signal/universe.py.
SEEDS_DIR = Path(__file__).resolve().parents[2] / "seeds"

# IDX equity codes are exactly 4 capital letters; warrants ("-W") and other
# instruments do not match.
STOCK_TICKER = re.compile(r"^[A-Z]{4}$")

# Indonesian month abbreviations as used in the Daftar Saham file.
# "Agu" and "Agt" are both seen for August.
MONTHS_ID = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "Mei": 5,
    "Jun": 6,
    "Jul": 7,
    "Agu": 8,
    "Agt": 8,
    "Sep": 9,
    "Okt": 10,
    "Nov": 11,
    "Des": 12,
}


def parse_companies(payload: dict) -> pd.DataFrame:
    """Map IDX API rows (under key "data") to UNIVERSE_COLUMNS.

    The field names are unverified guesses (see docs/sources.md), so a wrong
    guess shows up as a KeyError here rather than as silently empty data.
    """
    rows = payload["data"]
    listing = pd.to_datetime([r["TanggalPencatatan"] for r in rows])
    return pd.DataFrame(
        {
            "ticker": [r["KodeEmiten"] for r in rows],
            "name": [r["NamaEmiten"] for r in rows],
            "sector": [r["Sektor"] or None for r in rows],
            "board": [r["PapanPencatatan"] for r in rows],
            "listing_date": [d.date() for d in listing],
            "delisted_on": pd.NaT,
            "source": "idx_api",
        },
        columns=UNIVERSE_COLUMNS,
    )


def _seed_frame(ticker, name, sector, board, listing_date) -> pd.DataFrame:
    """Build a seed-sourced universe frame from parallel column values."""
    return pd.DataFrame(
        {
            "ticker": ticker,
            "name": name,
            "sector": sector,
            "board": board,
            "listing_date": listing_date,
            "delisted_on": pd.NaT,
            "source": "seed",
        },
        columns=UNIVERSE_COLUMNS,
    )


def load_seed_companies(path: Path) -> pd.DataFrame:
    """Read seeds/companies.csv. An empty sector becomes None, not NaN."""
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    dates = pd.to_datetime(raw["listing_date"])
    return _seed_frame(
        raw["ticker"].tolist(),
        raw["name"].tolist(),
        [s or None for s in raw["sector"]],
        raw["board"].tolist(),
        [d.date() for d in dates],
    )


def _parse_indonesian_date(text: str) -> date:
    """Turn '09 Des 1997' into a date; fail loudly on an unknown month.

    Guessing a month would silently corrupt listing dates, so we raise.
    """
    day, month, year = text.split()
    if month not in MONTHS_ID:
        raise ValueError(f"Unknown Indonesian month '{month}' in date '{text}'")
    return date(int(year), MONTHS_ID[month], int(day))


def load_daftar_saham(path: Path) -> pd.DataFrame:
    """Read IDX's hand-downloaded "Daftar Saham" Excel file.

    It has no sector column, so sector is None. The share count column is
    not needed for the universe and is ignored.
    """
    raw = pd.read_excel(path, dtype=str)
    return _seed_frame(
        raw["Kode"].str.strip().tolist(),
        raw["Nama Perusahaan"].str.strip().tolist(),
        None,
        raw["Papan Pencatatan"].str.strip().tolist(),
        [_parse_indonesian_date(t.strip()) for t in raw["Tanggal Pencatatan"]],
    )


def write_seed_companies(df: pd.DataFrame, path: Path) -> None:
    """Write a listed-companies frame as seeds/companies.csv.

    This is the reverse of `load_seed_companies`, so the committed seed can be
    regenerated from the Daftar Saham Excel file instead of being a file nobody
    can explain. Only the five seed columns are written; an empty sector is
    written as an empty cell.
    """
    columns = ["ticker", "name", "sector", "board", "listing_date"]
    out = df[columns].copy()
    out["listing_date"] = [d.isoformat() for d in out["listing_date"]]
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False)


def load_delisted(path: Path) -> pd.DataFrame:
    """Read seeds/delisted.csv (ticker, name, delisted_on, source_url)."""
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    repeated = sorted(raw.loc[raw["ticker"].duplicated(), "ticker"].unique())
    if repeated:
        raise ValueError(f"Duplicate tickers in {path.name}: {', '.join(repeated)}")
    raw["delisted_on"] = pd.to_datetime(raw["delisted_on"])
    return raw[["ticker", "name", "delisted_on"]]


def build_universe(listed: pd.DataFrame, delisted: pd.DataFrame) -> pd.DataFrame:
    """Union of listed and delisted companies, stock tickers only, sorted.

    A ticker in both lists keeps the listed row's attributes (they are
    richer) and takes its delisted_on from the delisted list, e.g. a company
    that was delisted and later relisted under the same code.
    """
    delisted_dates = delisted.set_index("ticker")["delisted_on"]
    listed = listed.copy()
    listed["delisted_on"] = listed["ticker"].map(delisted_dates)

    gone = delisted[~delisted["ticker"].isin(listed["ticker"])]
    delisted_only = pd.DataFrame(
        {
            "ticker": gone["ticker"],
            "name": gone["name"],
            "sector": None,
            "board": None,
            "listing_date": None,
            "delisted_on": gone["delisted_on"],
            "source": "delisted_seed",
        },
        columns=UNIVERSE_COLUMNS,
    )

    combined = pd.concat([listed, delisted_only], ignore_index=True)
    is_stock = combined["ticker"].str.match(STOCK_TICKER)
    return combined[is_stock].sort_values("ticker").reset_index(drop=True)


def refresh_universe(load_date: date) -> pd.DataFrame:
    """Build today's universe and save it (and the raw API rows) to raw/.

    Tries the IDX API first. If IDX blocks us, falls back to the manual seed
    rather than failing, so the rest of the pipeline can still run.
    """
    partition = f"load_date={load_date}"
    try:
        payload = polite_get(COMPANIES_URL)
    except SourceBlocked:
        log.warning("IDX company list is blocked; using seeds/companies.csv")
        listed = load_seed_companies(SEEDS_DIR / "companies.csv")
    else:
        # Raw rows are stored as fetched; cleaning belongs to phase 2.
        write_raw(
            pd.DataFrame(payload["data"]), "idx_companies", partition, "companies"
        )
        listed = parse_companies(payload)

    delisted = load_delisted(SEEDS_DIR / "delisted.csv")
    result = build_universe(listed, delisted)
    write_raw(result, "universe", partition, "universe")
    return result
