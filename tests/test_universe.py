"""Tests for the ticker universe. No network: polite_get is faked."""

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from idx_signal import config, universe
from idx_signal.http import SourceBlocked

FIXTURE = Path(__file__).parent / "fixtures" / "idx_companies.json"


def listed_frame(tickers):
    """A listed-companies frame with only tickers filled in."""
    return pd.DataFrame(
        {
            "ticker": tickers,
            "name": "n",
            "sector": None,
            "board": "Utama",
            "listing_date": date(2000, 1, 1),
            "delisted_on": pd.NaT,
            "source": "seed",
        }
    )


def test_parse_companies_maps_fields():
    payload = json.loads(FIXTURE.read_text())
    df = universe.parse_companies(payload)
    assert list(df.columns) == universe.UNIVERSE_COLUMNS
    assert df["ticker"].iloc[0] == payload["data"][0]["KodeEmiten"]
    assert (df["source"] == "idx_api").all()


def test_build_universe_filters_non_stock_codes():
    listed = listed_frame(["TLKM", "BBCA-W", "ABC", "BBCA"])
    delisted = pd.DataFrame(columns=["ticker", "name", "delisted_on"])
    result = universe.build_universe(listed, delisted)
    assert list(result["ticker"]) == ["BBCA", "TLKM"]


def test_build_universe_adds_delisted():
    delisted = pd.DataFrame(
        {
            "ticker": ["XXXX"],
            "name": ["PT Gone Tbk"],
            "delisted_on": [pd.Timestamp("2023-05-01")],
        }
    )
    result = universe.build_universe(listed_frame(["BBCA"]), delisted)
    row = result[result["ticker"] == "XXXX"].iloc[0]
    assert row["delisted_on"] == pd.Timestamp("2023-05-01")
    assert row["source"] == "delisted_seed"


def test_build_universe_ticker_in_both_keeps_listed_attributes():
    listed = listed_frame(["BBCA"])
    listed["name"] = "Listed Name"
    delisted = pd.DataFrame(
        {
            "ticker": ["BBCA"],
            "name": ["Other Name"],
            "delisted_on": [pd.Timestamp("2023-05-01")],
        }
    )
    result = universe.build_universe(listed, delisted)
    assert len(result) == 1
    assert result["name"].iloc[0] == "Listed Name"
    assert result["delisted_on"].iloc[0] == pd.Timestamp("2023-05-01")


def test_refresh_universe_falls_back_to_seed_when_blocked(monkeypatch, tmp_path):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))

    def blocked(*args, **kwargs):
        raise SourceBlocked("403")

    monkeypatch.setattr(universe, "polite_get", blocked)
    result = universe.refresh_universe(date(2026, 12, 6))

    assert not result.empty
    listed_rows = result[result["source"] != "delisted_seed"]
    assert (listed_rows["source"] == "seed").all()
    assert not (config.raw_dir() / "idx_companies").exists()
    assert (config.raw_dir() / "universe" / "load_date=2026-12-06").exists()


def write_xlsx(path, rows):
    df = pd.DataFrame(
        rows,
        columns=[
            "No",
            "Kode",
            "Nama Perusahaan",
            "Tanggal Pencatatan",
            "Saham",
            "Papan Pencatatan",
        ],
    )
    df.to_excel(path, index=False)


def test_load_daftar_saham_parses_indonesian_dates(tmp_path):
    path = tmp_path / "ds.xlsx"
    write_xlsx(
        path,
        [
            [1, "AAAA", "PT A Tbk", "09 Des 1997", "1.000", "Utama"],
            [2, "BBBB", "PT B Tbk", "15 Agu 2020", "2.000", "Pengembangan"],
        ],
    )
    df = universe.load_daftar_saham(path)
    assert list(df.columns) == universe.UNIVERSE_COLUMNS
    assert df["listing_date"].iloc[0] == date(1997, 12, 9)
    assert df["listing_date"].iloc[1] == date(2020, 8, 15)
    assert df["board"].iloc[1] == "Pengembangan"
    assert (df["source"] == "seed").all()


def test_load_daftar_saham_unknown_month_raises(tmp_path):
    path = tmp_path / "ds.xlsx"
    write_xlsx(path, [[1, "AAAA", "PT A Tbk", "09 Foo 1997", "1", "Utama"]])
    with pytest.raises(ValueError, match="Foo"):
        universe.load_daftar_saham(path)


def test_load_seed_companies_empty_sector_is_none(tmp_path):
    path = tmp_path / "companies.csv"
    path.write_text(
        "ticker,name,sector,board,listing_date\nAAAA,PT A,,Utama,1997-12-09\n"
    )
    df = universe.load_seed_companies(path)
    assert list(df.columns) == universe.UNIVERSE_COLUMNS
    assert df["sector"].iloc[0] is None
    assert df["listing_date"].iloc[0] == date(1997, 12, 9)


def test_write_seed_companies_round_trips(tmp_path):
    path = tmp_path / "companies.csv"
    frame = listed_frame(["AAAA", "BBBB"])
    universe.write_seed_companies(frame, path)
    assert path.read_text().splitlines()[0] == "ticker,name,sector,board,listing_date"
    back = universe.load_seed_companies(path)
    assert list(back["ticker"]) == ["AAAA", "BBBB"]
    assert back["listing_date"].iloc[0] == date(2000, 1, 1)
    assert back["sector"].iloc[0] is None


def test_load_delisted_rejects_duplicate_tickers(tmp_path):
    path = tmp_path / "delisted.csv"
    path.write_text(
        "ticker,name,delisted_on,source_url\n"
        "AAAA,A,2024-01-01,u\n"
        "BBBB,B,2024-01-02,u\n"
        "AAAA,A again,2024-02-01,u\n"
    )
    with pytest.raises(ValueError, match="AAAA"):
        universe.load_delisted(path)
