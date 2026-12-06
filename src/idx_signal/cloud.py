"""Loading raw Parquet into BigQuery (the cloud copy of the raw layer).

Raw files stay the source of truth. Each (source, load_date) becomes one
day-partition of `<project>.raw.<source>`, loaded with WRITE_TRUNCATE on the
partition decorator, so re-running a day replaces that day instead of
duplicating it. Tests use a fake client; nothing here runs at import time.
"""

import os
from datetime import date

import pandas as pd
from google.api_core.exceptions import NotFound
from google.cloud import bigquery

from idx_signal import config

RAW_DATASET = "raw"
RAW_SOURCES = ("universe", "prices", "actions")
# Only these carry load_kind; Phase 1 files predate it and were all full loads.
_LOAD_KIND_SOURCES = ("prices", "actions")
# Columns that must arrive as DATE.
DATE_COLUMNS = ("date", "listing_date", "delisted_on", "load_date")


def client(project: str | None = None) -> bigquery.Client:
    """Build a BigQuery client from GCP_PROJECT_ID and Application Default Credentials.

    Failing early with a pointer to the setup doc beats a cryptic auth error
    later. Credentials are never read or printed here; the library finds them.
    """
    project = project or os.environ.get("GCP_PROJECT_ID")
    if not project:
        raise RuntimeError("GCP_PROJECT_ID is not set. See docs/setup/google-cloud.md.")
    return bigquery.Client(project=project)


def ensure_dataset(bq, location: str) -> None:
    """Create the raw dataset in `location` if it does not exist yet."""
    dataset = bigquery.Dataset(f"{bq.project}.{RAW_DATASET}")
    dataset.location = location
    bq.create_dataset(dataset, exists_ok=True)


def _partition_dirs(source: str) -> list:
    """Local load_date=... folders for a source, oldest first."""
    root = config.raw_dir() / source
    return sorted(root.glob("load_date=*")) if root.exists() else []


def prepare(df: pd.DataFrame, source: str, load_date: date) -> pd.DataFrame:
    """Shape a raw frame for BigQuery (separate so tests can check what is sent)."""
    df = df.copy()
    # The hive folder name is not inside the files, so add it as a column.
    df["load_date"] = load_date
    if source in _LOAD_KIND_SOURCES:
        if "load_kind" not in df.columns:
            df["load_kind"] = "full"
        df["load_kind"] = df["load_kind"].fillna("full")
    # BigQuery infers DATE only from python dates; Timestamps would become
    # TIMESTAMP/DATETIME and break date comparisons in the models.
    for col in DATE_COLUMNS:
        if col in df.columns:
            df[col] = [None if pd.isna(v) else pd.Timestamp(v).date() for v in df[col]]
            df[col] = df[col].astype(object)
    return df


def date_schema(df: pd.DataFrame) -> list[bigquery.SchemaField]:
    """Explicit DATE fields for the date columns present in df."""
    return [bigquery.SchemaField(c, "DATE") for c in DATE_COLUMNS if c in df.columns]


def _load_dir(bq, source: str, folder, load_date: date) -> int:
    """Load one local partition folder into its BigQuery day-partition."""
    files = sorted(folder.glob("*.parquet"))
    if not files:
        return 0
    df = prepare(
        pd.concat([pd.read_parquet(f) for f in files], ignore_index=True),
        source,
        load_date,
    )

    job_config = bigquery.LoadJobConfig(
        # Pin DATE columns: an all-null one (delisted_on) would otherwise be
        # inferred as STRING. The library infers the remaining columns.
        schema=date_schema(df),
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        time_partitioning=bigquery.TimePartitioning(
            field="load_date", type_=bigquery.TimePartitioningType.DAY
        ),
        schema_update_options=[bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION],
    )
    table = f"{bq.project}.{RAW_DATASET}.{source}"
    try:
        bq.get_table(table)
        # The $YYYYMMDD decorator targets one partition, so truncate only
        # replaces that day.
        destination = f"{table}${load_date.strftime('%Y%m%d')}"
    except NotFound:
        # A decorator on a missing table fails; loading to the bare id creates
        # it partitioned by load_date (the first run only).
        destination = table
    bq.load_table_from_dataframe(df, destination, job_config=job_config).result()
    return len(df)


def load_partition(bq, source: str, load_date: date) -> int:
    """Load one source's raw files for `load_date`; return rows loaded."""
    folder = config.raw_dir() / source / f"load_date={load_date.isoformat()}"
    if not folder.exists():
        return 0
    return _load_dir(bq, source, folder, load_date)


def load_day(bq, load_date: date) -> dict[str, int]:
    """Load every source for one day."""
    return {s: load_partition(bq, s, load_date) for s in RAW_SOURCES}


def bootstrap(bq) -> dict[str, int]:
    """Load every local partition of every source (one-off backfill of the cloud)."""
    totals = dict.fromkeys(RAW_SOURCES, 0)
    for source in RAW_SOURCES:
        for folder in _partition_dirs(source):
            day = date.fromisoformat(folder.name.removeprefix("load_date="))
            totals[source] += _load_dir(bq, source, folder, day)
    return totals


def _rows(bq, sql: str):
    """Run a query; None if a referenced table does not exist yet (first run)."""
    try:
        return list(bq.query(sql).result())
    except NotFound:
        return None


def recently_active_tickers(bq) -> set[str]:
    """Stocks that traded on any of the 5 latest trading days (expected_active).

    Empty before the marts exist, which switches the blocking check off on the
    very first run.
    """
    rows = _rows(
        bq,
        f"""
        select distinct ticker
        from `{bq.project}.marts.fct_daily_price`
        where has_trade
          and ticker != 'IHSG'
          and date in (
              select date from `{bq.project}.marts.dim_date`
              order by date desc limit 5
          )
        """,
    )
    return {r["ticker"] for r in rows or []}


def tickers_with_full_load(bq) -> set[str]:
    """Tickers that already have a full-history load in raw.prices.

    Rows from before load_kind existed count as full. The rest need a full
    load before daily top-ups make sense.
    """
    rows = _rows(
        bq,
        f"""
        select distinct ticker
        from `{bq.project}.{RAW_DATASET}.prices`
        where coalesce(load_kind, 'full') = 'full'
        """,
    )
    return {r["ticker"] for r in rows or []}


def latest_ihsg_date(bq) -> date | None:
    """Newest IHSG date in raw.prices: where the next daily fetch starts from."""
    rows = _rows(
        bq,
        f"""
        select max(date) as d
        from `{bq.project}.{RAW_DATASET}.prices`
        where ticker = 'IHSG'
        """,
    )
    return rows[0]["d"] if rows else None
