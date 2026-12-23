"""Tests for the backtest report: rendered from a tiny hand-made warehouse."""

from datetime import date

import duckdb
import pandas as pd
import pytest
from test_backtest_store import make_baseline, make_gate, make_result
from test_portfolio_store import make_daily, make_results

from idx_signal.backtest import report, store
from idx_signal.portfolio.store import write_portfolios

DISCLAIMER = "Strategy output based on past data, not investment advice."


def _marts(con, run_id: str, pairs: int = 12):
    """Stand-ins for the two dbt marts the report reads (made by hand here)."""
    con.execute("CREATE SCHEMA IF NOT EXISTS marts")
    con.execute(
        f"""
        CREATE TABLE marts.fct_backtest_trade AS
        SELECT '{run_id}' AS run_id, strategy, ticker, exit_reason, net_return,
               board_history_unknown
        FROM (VALUES
            ('ma_cross', 'AAAA', 'signal', 0.10, false),
            ('ma_cross', 'AAAA', 'forced_exit', -0.02, false),
            ('ma_cross', 'BBBB', 'open_at_end', 0.50, true)
        ) AS t(strategy, ticker, exit_reason, net_return, board_history_unknown)
        """
    )
    # `pairs` qualified pairs: more than the 10 the report may list.
    rows = ", ".join(
        f"('ma_cross', 'T{i:03d}', 20, 0.5, {0.01 * (i + 1)}, 0.2, 0.1, 0.3, "
        f"0.4, 25.0, true, true, true, false)"
        for i in range(pairs)
    )
    con.execute(
        f"""
        CREATE TABLE marts.fct_strategy_performance AS
        SELECT '{run_id}' AS run_id, * FROM (VALUES {rows}) AS t(
            strategy, ticker, trades, win_rate, mean_net, buy_and_hold_return,
            ihsg_return, max_drawdown, total_compounded, exposure_pct,
            pair_qualified, strategy_qualified, may_signal, board_history_unknown)
        """
    )


def _row(text: str, start: str) -> str:
    """The one table line that begins with `start`."""
    rows = [line for line in text.splitlines() if line.startswith(start)]
    assert len(rows) == 1, (start, rows)
    return rows[0]


@pytest.fixture
def con():
    connection = duckdb.connect(":memory:")
    run_id = store.write_results(
        connection,
        make_result(),
        make_baseline(),
        make_gate(),
        git_commit="abc1234",
        data_end=date(2026, 1, 15),
    )
    _marts(connection, run_id)
    yield connection
    connection.close()


def test_report_month_comes_from_data_end(con):
    month, _ = report.build_report(con)
    assert month == "2026-01"


def test_report_has_the_required_sections(con):
    _, text = report.build_report(con)
    assert DISCLAIMER in text
    # Survivorship wording from the parent spec, with the actual counts.
    assert "results are biased upward" in text
    assert "delisted stocks are missing" in text
    for heading in (
        "Pooled out-of-sample results",
        "Qualifying pairs versus chance",
        "Parameters chosen per fold",
        "Skipped signals",
        "Coverage and survivorship",
        "Top 10 qualifying pairs",
    ):
        assert heading in text
    # Pooled numbers: open_at_end excluded, so 2 closed trades, win rate 50%.
    row = _row(text, "| ma_cross | 2 |")
    assert "| 50.0% |" in row  # win rate: one winner of two closed trades
    assert "| 4.0% |" in row  # mean net: (10% - 2%) / 2
    assert "| 40.0% |" in row  # median strategy return per pair
    assert "| 20.0% |" in row  # median buy-and-hold
    assert "| 10.0% |" in row  # IHSG
    assert "like-for-like" in text.lower()
    assert "not results" in text
    # forced_exit and board_history_unknown counts are stated.
    assert "forced_exit" in text
    assert "board_history_unknown" in text
    # Chance baseline: repeats 3 and 5 average to 4.0 (the ma_cross row).
    chance_row = _row(text, "| ma_cross | yes |")
    assert "| 4.0 | 2 |" in chance_row
    # Parameters chosen per fold: this fold had no eligible set.
    assert "no eligible set" in text


def test_report_says_which_rules_pass_the_gate(con):
    _, text = report.build_report(con)
    section = text.split("## Which rules pass the gate")[1].split("\n## ")[0]
    row = _row(section, "| ma_cross |")
    assert "| no | only 0 test years have 30 trades, needs 3 | 0 of 0 | 1 |" in row
    assert "n/a" in row  # no random mean to compare with


def test_report_lists_at_most_ten_pairs(con):
    _, text = report.build_report(con)
    listed = [line for line in text.splitlines() if line.startswith("| T0")]
    assert len(listed) == 10
    # Best first: the highest mean net return is T011.
    assert listed[0].startswith("| T011")


def test_report_without_results_is_a_clear_error():
    empty = duckdb.connect(":memory:")
    with pytest.raises(report.NoResultsError, match="idx backtest"):
        report.build_report(empty)


def test_write_report_creates_folder_and_file(con, tmp_path):
    target = tmp_path / "reports"  # does not exist yet
    path = report.write_report(con, target)
    assert path == target / "backtest-2026-01.md"
    assert DISCLAIMER in path.read_text(encoding="utf-8")


def test_report_refuses_marts_from_another_run(con):
    con.execute("UPDATE marts.fct_strategy_performance SET run_id = 'older-run'")
    with pytest.raises(report.NoResultsError, match="different runs"):
        report.build_report(con)


def test_report_refuses_trade_mart_from_another_run(con):
    con.execute("UPDATE marts.fct_backtest_trade SET run_id = 'older-run'")
    with pytest.raises(report.NoResultsError, match="different runs"):
        report.build_report(con)


def test_report_shows_the_may_signal_count(con):
    _, text = report.build_report(con)
    # 12 qualifying pairs, all of them may signal.
    assert "| ma_cross | yes | 12 | 12 | 12 |" in text


def test_report_of_a_backtest_from_before_the_gate_still_works(con):
    con.execute("DROP TABLE backtest.rule_gate")
    _, text = report.build_report(con)
    section = text.split("## Which rules pass the gate")[1].split("\n## ")[0]
    assert "Not judged yet: run `idx backtest` again." in section
    assert "Pooled out-of-sample results" in text


# --- the portfolio simulation -------------------------------------------------


def _portfolios(con, run_id: str | None = None):
    """Two portfolios with every amount and every limit, as `idx portfolio` stores them."""
    rows = []
    limits = [(a, 10, 2) for a in (10, 25, 50, 100, 250)]
    limits += [(100, p, n) for p in (5, 10, 20) for n in (1, 2, 5) if (p, n) != (10, 2)]
    for name, period in (("ma_cross", "since_2023"), ("digest", "since_digest")):
        for amount, positions, new in limits:
            start = amount * 1_000_000
            rows.append(
                make_results(
                    name,
                    period=period,
                    is_main=(amount, positions, new) == (100, 10, 2),
                    max_positions=positions,
                    max_new_per_day=new,
                    start_balance=start,
                    final_best=start * (0.8 if positions == 10 else 1.3),
                    final_random_p5=start * 0.5,
                    final_random_p95=start * 0.9,
                    final_ihsg=start * 0.7,
                    worst_fall_best=-0.4,
                    worst_fall_ihsg=-0.46,
                    beaten_share=0.93,
                    win_rate=0.41,
                    trades_taken=148,
                    verdict="no better than random",
                )
            )
    (latest,) = con.execute("SELECT run_id FROM backtest.runs").fetchone()
    write_portfolios(con, pd.concat(rows), make_daily(), latest)
    if run_id is not None:  # left over from an older backtest
        con.execute(f"UPDATE backtest.portfolio_results SET run_id = '{run_id}'")


def _portfolio_section(con) -> str:
    _, text = report.build_report(con)
    return text.split("## With limited money")[1].split("\n## ")[0]


def test_report_shows_the_portfolios(con):
    _portfolios(con)
    section = _portfolio_section(con)
    assert (
        "| digest | since_digest | 80.0 | 70.0 | -40.0% | -46.0% | 50.0 to 90.0"
        " | 93.0% | 148 | 41.0% | no better than random |"
    ) in section
    assert "| ma_cross | since_2023 | 80.0 |" in section
    assert "| Portfolio | Period | Rp10m | Rp25m | Rp50m | Rp100m | Rp250m |" in section
    assert "| digest | since_digest | -20.0% | -20.0% | -20.0% |" in section
    assert "| Portfolio | Period | 5 / 1 | 5 / 2 | 5 / 5 | 10 / 1 | 10 / 2 |" in section
    assert "| digest | since_digest | 30.0% | 30.0% | 30.0% | -20.0% |" in section


def test_report_without_portfolios_still_works(con):
    missing = "Not simulated for this backtest yet: run `idx portfolio`."
    assert missing in _portfolio_section(con)
    _portfolios(con, run_id="an-older-run")
    section = _portfolio_section(con)
    assert missing in section
    assert "digest" not in section
