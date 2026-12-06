import pandas as pd
import pytest

from idx_signal import storage


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    return tmp_path


def test_write_raw_creates_partitioned_file():
    df = pd.DataFrame({"close": [9000, 9100]})
    path = storage.write_raw(df, "prices", "load_date=2026-12-06", "BBCA")
    assert path.as_posix().endswith("prices/load_date=2026-12-06/BBCA.parquet")
    back = pd.read_parquet(path)
    assert len(back) == 2
    assert "_loaded_at" in back.columns


def test_write_raw_overwrites_same_name():
    part = "load_date=2026-12-06"
    storage.write_raw(pd.DataFrame({"close": [1, 2]}), "prices", part, "BBCA")
    path = storage.write_raw(pd.DataFrame({"close": [1, 2, 3]}), "prices", part, "BBCA")
    assert len(pd.read_parquet(path)) == 3


def test_raw_exists():
    part = "load_date=2026-12-06"
    assert not storage.raw_exists("prices", part, "BBCA")
    storage.write_raw(pd.DataFrame({"close": [1]}), "prices", part, "BBCA")
    assert storage.raw_exists("prices", part, "BBCA")
