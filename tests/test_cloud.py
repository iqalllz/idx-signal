"""Tests for the BigQuery loader. A fake client records calls: no network."""

from datetime import date

import pandas as pd
import pytest
from google.api_core.exceptions import NotFound
from google.cloud import bigquery

from idx_signal import cloud, storage


class FakeJob:
    def result(self):
        return None


class FakeQueryJob:
    def __init__(self, rows):
        self._rows = rows

    def result(self):
        return self._rows


class FakeClient:
    project = "proj"

    def __init__(self, rows=None, error=None):
        self.loads = []
        self.queries = []
        self.datasets = []
        self.rows = rows or []
        self.error = error
        self.missing = set()

    def load_table_from_dataframe(self, df, destination, job_config=None):
        self.loads.append((df.copy(), destination, job_config))
        return FakeJob()

    def get_table(self, table):
        if table in self.missing:
            raise NotFound("no table")
        return object()

    def create_dataset(self, dataset, exists_ok=False):
        self.datasets.append((dataset, exists_ok))

    def query(self, sql):
        self.queries.append(sql)
        if self.error:
            raise self.error
        return FakeQueryJob(self.rows)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("IDX_DATA_DIR", str(tmp_path))
    return tmp_path


def _write(source, day, name="BBCA", **cols):
    df = pd.DataFrame({"date": [pd.Timestamp("2026-12-04")], "close": [9000.0], **cols})
    storage.write_raw(df, source, f"load_date={day}", name)


def test_load_partition_truncates_one_partition():
    _write("prices", "2026-12-06")
    bq = FakeClient()
    assert cloud.load_partition(bq, "prices", date(2026, 12, 6)) == 1
    _, destination, config = bq.loads[0]
    assert destination == "proj.raw.prices$20261206"
    assert config.write_disposition == bigquery.WriteDisposition.WRITE_TRUNCATE
    assert config.time_partitioning.field == "load_date"
    assert config.time_partitioning.type_ == bigquery.TimePartitioningType.DAY
    assert {f.name for f in config.schema} == {"date", "load_date"}
    assert config.schema_update_options == [
        bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION
    ]


def test_load_partition_adds_load_date_and_default_load_kind():
    _write("prices", "2026-12-06", "AAA")
    _write("prices", "2026-12-06", "BBB", load_kind="daily")
    bq = FakeClient()
    assert cloud.load_partition(bq, "prices", date(2026, 12, 6)) == 2
    df = bq.loads[0][0]
    assert sorted(df["load_kind"]) == ["daily", "full"]
    assert set(df["load_date"]) == {date(2026, 12, 6)}
    # DATE columns must be python dates (not Timestamps) so BigQuery infers DATE.
    assert all(type(v) is date for v in df["date"])
    assert all(type(v) is date for v in df["load_date"])


def test_universe_gets_no_load_kind():
    _write("universe", "2026-12-06")
    bq = FakeClient()
    cloud.load_partition(bq, "universe", date(2026, 12, 6))
    assert "load_kind" not in bq.loads[0][0].columns


def test_load_partition_no_files_no_call():
    bq = FakeClient()
    assert cloud.load_partition(bq, "prices", date(2026, 12, 6)) == 0
    assert bq.loads == []


def test_load_day_covers_every_source():
    _write("prices", "2026-12-06")
    bq = FakeClient()
    assert cloud.load_day(bq, date(2026, 12, 6)) == {
        "universe": 0,
        "prices": 1,
        "actions": 0,
    }


def test_bootstrap_loads_every_partition():
    _write("prices", "2026-12-05")
    _write("prices", "2026-12-06")
    _write("actions", "2026-12-06")
    bq = FakeClient()
    assert cloud.bootstrap(bq) == {"universe": 0, "prices": 2, "actions": 1}
    assert [d for _, d, _ in bq.loads] == [
        "proj.raw.prices$20261205",
        "proj.raw.prices$20261206",
        "proj.raw.actions$20261206",
    ]


def test_ensure_dataset_creates_in_location():
    bq = FakeClient()
    cloud.ensure_dataset(bq, "asia-southeast2")
    dataset, exists_ok = bq.datasets[0]
    assert dataset.dataset_id == "raw"
    assert dataset.location == "asia-southeast2"
    assert exists_ok is True


def test_client_requires_project(monkeypatch):
    monkeypatch.delenv("GCP_PROJECT_ID", raising=False)
    with pytest.raises(RuntimeError, match="docs/setup/google-cloud.md"):
        cloud.client()


def test_client_uses_env_project(monkeypatch):
    monkeypatch.setenv("GCP_PROJECT_ID", "p1")
    seen = {}
    monkeypatch.setattr(
        bigquery, "Client", lambda project: seen.setdefault("project", project)
    )
    cloud.client()
    assert seen["project"] == "p1"


def test_recently_active_tickers():
    bq = FakeClient(rows=[{"ticker": "BBCA"}, {"ticker": "BBRI"}])
    assert cloud.recently_active_tickers(bq) == {"BBCA", "BBRI"}
    assert "proj.marts.fct_daily_price" in bq.queries[0]


def test_recently_active_tickers_missing_marts():
    assert cloud.recently_active_tickers(FakeClient(error=NotFound("x"))) == set()


def test_tickers_with_full_load():
    bq = FakeClient(rows=[{"ticker": "BBCA"}])
    assert cloud.tickers_with_full_load(bq) == {"BBCA"}
    assert "coalesce(load_kind, 'full') = 'full'" in bq.queries[0]


def test_tickers_with_full_load_missing_table():
    assert cloud.tickers_with_full_load(FakeClient(error=NotFound("x"))) == set()


def test_latest_ihsg_date():
    bq = FakeClient(rows=[{"d": date(2026, 12, 4)}])
    assert cloud.latest_ihsg_date(bq) == date(2026, 12, 4)


def test_latest_ihsg_date_empty_or_missing():
    assert cloud.latest_ihsg_date(FakeClient(rows=[{"d": None}])) is None
    assert cloud.latest_ihsg_date(FakeClient(error=NotFound("x"))) is None


def test_first_load_into_missing_table_uses_bare_id():
    _write("prices", "2026-12-06")
    bq = FakeClient()
    bq.missing = {"proj.raw.prices"}
    cloud.load_partition(bq, "prices", date(2026, 12, 6))
    assert bq.loads[0][1] == "proj.raw.prices"


def test_universe_types_infer_string_and_date():
    from google.cloud.bigquery import _pandas_helpers

    raw = pd.DataFrame(
        {
            "ticker": ["AAA", "BBB"],
            "sector": [None, None],
            "board": ["", ""],
            "listing_date": [date(2020, 1, 2), None],
            "delisted_on": [pd.NaT, pd.NaT],
        }
    )
    df = cloud.prepare(raw, "universe", date(2026, 12, 6))
    # The library infers the rest; date columns are pinned explicitly because an
    # all-null one would be inferred as STRING.
    explicit = cloud.date_schema(df)
    schema = {
        f.name: f.field_type
        for f in _pandas_helpers.dataframe_to_bq_schema(df, explicit)
    }
    assert schema["sector"] == "STRING"
    assert schema["board"] == "STRING"
    for col in ("listing_date", "delisted_on", "load_date"):
        assert schema[col] == "DATE", col
    assert all(type(v) is date for v in df["load_date"])
    assert df["delisted_on"].isna().all()
