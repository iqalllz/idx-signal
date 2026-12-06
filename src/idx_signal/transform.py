"""Run dbt from Python, so the CLI and tests share one entry point."""

import os
from pathlib import Path

from dbt.cli.main import dbtRunner

from idx_signal import config

# <repo>/transform: this file is <repo>/src/idx_signal/transform.py.
PROJECT_DIR = Path(__file__).resolve().parents[2] / "transform"


def run_dbt(args: list[str]) -> bool:
    """Run one dbt command in-process and return True if it succeeded.

    The profile reads the database path from IDX_WAREHOUSE_PATH, so we set it
    from config.warehouse_path() (which honours IDX_DATA_DIR) on every call.
    dbt writes its own output to stdout.
    """
    os.environ["IDX_WAREHOUSE_PATH"] = str(config.warehouse_path())
    result = dbtRunner().invoke(
        args + ["--project-dir", str(PROJECT_DIR), "--profiles-dir", str(PROJECT_DIR)]
    )
    return result.success


def ensure_packages() -> None:
    """Run `dbt deps` (needs network) unless dbt_utils is already installed."""
    installed = (PROJECT_DIR / "dbt_packages" / "dbt_utils").exists()
    if not installed and not run_dbt(["deps"]):
        raise RuntimeError("dbt deps failed")
