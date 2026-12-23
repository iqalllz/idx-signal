"""Write the data files of the React site.

    uv run python web/export_data.py web/public/data

The browser gets these files and nothing else: no database, no token. All the
arithmetic happens here, with the same functions the Streamlit pages use, so the
two cannot disagree; React only draws.

    today.json, strategies.json, portfolio.json, live.json   one per page
    stocks.json                     the list, for the search box
    stock/BBCA.json                 one per stock
    balance/digest-since_digest-100.json   the lines of one portfolio chart

The files name stocks and signals. They are private: web/public/data is in
.gitignore, and this script prints counts only. It lives here and not in
dashboard/ because it also needs the pipeline package (for the holidays), which the
Streamlit app must never import.
"""

import os
import shutil
import sys
from pathlib import Path

import duckdb
from export import live, portfolio, source, stocks, strategies, today
from export.convert import to_json

import queries


def _write(path: Path, page) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_json(page), encoding="utf-8")


def write_all(con, folder: Path) -> dict:
    """Write every file into `folder`. Returns how many of each, for the log."""
    now = today.page(con)
    _write(folder / "today.json", now)
    _write(folder / "strategies.json", strategies.page(con))
    _write(folder / "live.json", live.page(con))

    money = portfolio.page(con)
    _write(folder / "portfolio.json", money)
    balances = 0
    for one in money["portfolios"]:
        for period in one["periods"]:
            for amount in period["amounts"]:
                start = amount["money"]
                lines = portfolio.balances(con, one["id"], period["id"], start)
                name = f"{one['id']}-{period['id']}-{start // 1_000_000}.json"
                _write(folder / "balance" / name, lines)
                balances += 1

    on_trial = stocks.new_rules(con)
    entries = []
    for company in queries.companies(con).itertuples():
        stock = stocks.page(con, company, on_trial)
        entries.append(stocks.list_entry(stock))
        _write(folder / "stock" / f"{company.ticker}.json", stock)
    _write(folder / "stocks.json", entries)
    return {
        "day": now["day"],
        "new": len(now.get("signals", [])),
        "to sell": len(now.get("to_sell", [])),
        "held": len(now.get("held", [])),
        "stocks": len(entries),
        "balances": balances,
    }


def replace_folder(new: Path, target: Path) -> None:
    """Put `new` in the place of `target`, so a stock that is gone leaves no file."""
    old = target.with_name(target.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if target.exists():
        target.rename(old)
    new.rename(target)
    shutil.rmtree(old, ignore_errors=True)


def main(target: Path) -> None:
    local = os.environ.get("IDX_DASHBOARD_DB")
    token = os.environ.get("MOTHERDUCK_TOKEN")
    if not local and not token:
        sys.exit("Set IDX_DASHBOARD_DB (a local file) or MOTHERDUCK_TOKEN.")
    # Only ever replace a folder that this script made.
    if target.exists() and not (target / "stocks.json").exists():
        sys.exit(f"{target} exists and does not look like an earlier export.")
    new = target.with_name(target.name + ".new")
    shutil.rmtree(new, ignore_errors=True)
    try:
        if local:
            con = source.open_file(local)
        else:
            con = source.copy_tables(source.open_cloud(token), source.DATABASE)
        done = write_all(con, new)
    except duckdb.Error as error:
        # The driver's text can contain the share's address, so only the type.
        sys.exit(f"Cannot read the data ({type(error).__name__}).")
    replace_folder(new, target)
    # Counts only, never tickers: this line may end up in a public log.
    print(", ".join(f"{name} {value}" for name, value in done.items()))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python web/export_data.py <folder>")
    main(Path(sys.argv[1]))
