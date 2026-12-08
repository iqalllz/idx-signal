"""Static checks on the GitHub Actions workflows.

We cannot run Actions locally, so these tests guard the properties that matter
most: the schedule, least privilege, and that the MotherDuck token only ever
comes from a repository secret.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text())


def triggers(wf):
    # PyYAML (YAML 1.1) parses the bare key `on` as boolean True.
    return wf.get("on", wf.get(True))


def steps(wf, job):
    return wf["jobs"][job]["steps"]


def run_lines(wf, job):
    return [s["run"] for s in steps(wf, job) if "run" in s]


def test_ci_runs_lint_and_tests():
    wf = load("ci.yml")
    assert set(triggers(wf)) == {"push", "pull_request"}
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["test"]
    assert job["runs-on"] == "ubuntu-latest"
    assert job["timeout-minutes"] == 15
    uses = [s["uses"] for s in steps(wf, "test") if "uses" in s]
    # setup-uv publishes no floating major tag (v10 does not exist): pin a release.
    assert "astral-sh/setup-uv@v10.4.2" in uses
    runs = run_lines(wf, "test")
    assert "uv sync --locked" in runs
    assert "uv run ruff format --check" in runs
    assert "uv run ruff check" in runs
    assert "uv run pytest -q" in runs
    assert "secrets." not in (WORKFLOWS / "ci.yml").read_text()  # CI needs no secret


def test_daily_schedule_and_dispatch():
    on = triggers(load("daily.yml"))
    assert on["schedule"] == [{"cron": "0 11 * * 1-5"}]
    assert "workflow_dispatch" in on


def test_daily_least_privilege_and_concurrency():
    wf = load("daily.yml")
    assert wf["permissions"] == {"contents": "read"}
    assert wf["concurrency"]["group"] == "motherduck-writes"
    assert wf["concurrency"]["cancel-in-progress"] is False
    assert wf["jobs"]["run"]["timeout-minutes"] == 45


def test_daily_uses_secret_not_inline_token():
    text = (WORKFLOWS / "daily.yml").read_text()
    wf = load("daily.yml")
    assert not any(
        s.get("uses", "").startswith("google-github-actions/") for s in steps(wf, "run")
    )
    for old in ("GCP_", "BQ_", "google-github-actions", "private_key"):
        assert old not in text
    # The token is read only through the secrets context, never written out.
    assert text.count("secrets.") == text.count("${{ secrets.MOTHERDUCK_TOKEN }}")
    assert "${{ secrets.MOTHERDUCK_TOKEN }}" in text
    # No literal token-looking value (a MotherDuck token is a long JWT).
    assert "eyJ" not in text
    assert not re.search(r"(?i)token\s*[:=]\s*[\"']?[A-Za-z0-9_-]{20,}", text)


def test_daily_runs_pipeline_with_token_only_on_run_step():
    wf = load("daily.yml")
    run = [s for s in steps(wf, "run") if s.get("name") == "Run daily pipeline"]
    assert len(run) == 1
    assert run[0]["run"] == "uv run idx daily --target prod"
    assert run[0]["env"] == {"MOTHERDUCK_TOKEN": "${{ secrets.MOTHERDUCK_TOKEN }}"}
    assert "env" not in wf
    assert "env" not in wf["jobs"]["run"]
    others = [s for s in steps(wf, "run") if s is not run[0]]
    assert all("env" not in s for s in others)
    assert "uv sync --locked" in run_lines(wf, "run")


def test_daily_failure_summary_step():
    wf = load("daily.yml")
    last = steps(wf, "run")[-1]
    assert last["if"] == "failure()"
    assert "$GITHUB_STEP_SUMMARY" in last["run"]
    assert "Run daily pipeline" in last["run"]


def test_gitignore_blocks_key_files():
    lines = (ROOT / ".gitignore").read_text().splitlines()
    for pattern in ("*-key.json", "gcp-*.json", "key.json"):
        assert pattern in lines


def test_daily_pins_existing_setup_uv_release():
    uses = [s["uses"] for s in steps(load("daily.yml"), "run") if "uses" in s]
    assert "astral-sh/setup-uv@v10.4.2" in uses


def test_monthly_backtest_schedule_and_shared_concurrency():
    wf = load("monthly-backtest.yml")
    on = triggers(wf)
    assert on["schedule"] == [{"cron": "0 13 1 * *"}]
    assert "workflow_dispatch" in on
    assert wf["permissions"] == {"contents": "read"}
    # Same group as daily.yml: the two never write to MotherDuck at once.
    assert wf["concurrency"] == load("daily.yml")["concurrency"]
    assert wf["jobs"]["run"]["timeout-minutes"] == 45


def test_monthly_backtest_token_only_on_run_step_and_pins():
    text = (WORKFLOWS / "monthly-backtest.yml").read_text()
    wf = load("monthly-backtest.yml")
    run = [s for s in steps(wf, "run") if s.get("name") == "Run monthly backtest"]
    assert len(run) == 1
    assert run[0]["run"] == "uv run idx backtest --target prod"
    assert run[0]["env"] == {"MOTHERDUCK_TOKEN": "${{ secrets.MOTHERDUCK_TOKEN }}"}
    assert "env" not in wf
    assert "env" not in wf["jobs"]["run"]
    assert all("env" not in s for s in steps(wf, "run") if s is not run[0])
    assert text.count("secrets.") == text.count("${{ secrets.MOTHERDUCK_TOKEN }}")
    uses = [s["uses"] for s in steps(wf, "run") if "uses" in s]
    assert "actions/checkout@v7" in uses
    assert "astral-sh/setup-uv@v10.4.2" in uses
    assert "uv sync --locked" in run_lines(wf, "run")
    last = steps(wf, "run")[-1]
    assert last["if"] == "failure()"
    assert "$GITHUB_STEP_SUMMARY" in last["run"]


def test_reports_folder_is_git_ignored():
    # data/ is ignored, so data/reports/ (private results) can never be committed.
    assert "data/" in (ROOT / ".gitignore").read_text().splitlines()
