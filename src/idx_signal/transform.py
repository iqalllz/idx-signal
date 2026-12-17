"""Run dbt from Python, so the CLI and tests share one entry point."""

import os
from pathlib import Path

from dbt.cli.main import dbtRunner

from idx_signal import cloud, config

# <repo>/transform: this file is <repo>/src/idx_signal/transform.py.
PROJECT_DIR = Path(__file__).resolve().parents[2] / "transform"

# These models read tables that only a later job writes (`idx backtest`, `idx
# signals`, `idx trial`). On a fresh warehouse the tables do not exist, so every
# ordinary build leaves the models out; each job builds its own.
DAILY_EXCLUDES = [
    "--exclude",
    "tag:backtest",
    "--exclude",
    "tag:signals",
    "--exclude",
    "tag:trial",
]


def run_dbt(args: list[str], target: str = "dev") -> bool:
    """Run one dbt command in-process and return True if it succeeded.

    `target` picks a profile in profiles.yml: "dev" is the local DuckDB file,
    "prod" is MotherDuck. dbt writes its own output to stdout.
    """
    if target == "dev":
        # The dev profile reads the database path from IDX_WAREHOUSE_PATH, so
        # set it from config.warehouse_path() (which honours IDX_DATA_DIR).
        os.environ["IDX_WAREHOUSE_PATH"] = str(config.warehouse_path())
    elif target == "prod":
        path = cloud.database_path()
        # The prod profile reads the database path from IDX_CLOUD_PATH.
        os.environ["IDX_CLOUD_PATH"] = path
        if path.startswith("md:"):
            # Fail early with a pointer to the setup guide, not a dbt error.
            token = os.environ.get("MOTHERDUCK_TOKEN")
            if not token:
                raise RuntimeError(
                    "MOTHERDUCK_TOKEN is not set. See docs/setup/motherduck.md."
                )
            # The DuckDB motherduck extension reads this lowercase name.
            os.environ["motherduck_token"] = token
            # dbt-duckdb cannot create a missing MotherDuck database, but
            # cloud.connect() does: open and close it once before dbt starts.
            cloud.connect().close()
    result = dbtRunner().invoke(
        args
        + ["--target", target]
        + ["--project-dir", str(PROJECT_DIR), "--profiles-dir", str(PROJECT_DIR)]
    )
    return result.success


def ensure_packages() -> None:
    """Run `dbt deps` (needs network) unless dbt_utils is already installed."""
    installed = (PROJECT_DIR / "dbt_packages" / "dbt_utils").exists()
    if not installed and not run_dbt(["deps"]):
        raise RuntimeError("dbt deps failed")
