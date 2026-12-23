"""Static checks on the GitHub Actions workflows.

We cannot run Actions locally, so these tests guard the properties that matter
most: the schedule, least privilege, and that the MotherDuck token only ever
comes from a repository secret.
"""

import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from idx_signal.config import last_evening_jakarta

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


def test_ci_checks_the_react_page():
    job = load("ci.yml")["jobs"]["web"]
    assert job["defaults"]["run"]["working-directory"] == "web"
    # npm ci, not npm install: only the locked versions.
    assert run_lines(load("ci.yml"), "web") == ["npm ci", "npm test", "npm run build"]


def test_the_react_sites_data_cannot_be_committed():
    # The repository is public and the file names today's signals.
    path = "web/public/data/today.json"
    ignored = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT, check=False)
    assert ignored.returncode == 0


def test_daily_schedule_and_dispatch():
    on = triggers(load("daily.yml"))
    # One main start and three retries: GitHub sometimes skips a run entirely.
    assert [entry["cron"] for entry in on["schedule"]] == [
        "17 11 * * 1-5",
        "47 12 * * 1-5",
        "23 14 * * 1-5",
        "41 22 * * 1-5",
    ]
    # Not minute 0: GitHub says the start of every hour is its busiest time.
    assert all(not entry["cron"].startswith("0 ") for entry in on["schedule"])
    assert "workflow_dispatch" in on


def test_every_daily_start_works_for_the_same_evening():
    # The last retry falls after midnight in Jakarta. All four must still
    # cover the same trading day, or a retry would look for the wrong prices.
    monday = datetime(2026, 12, 7, tzinfo=UTC)
    for entry in triggers(load("daily.yml"))["schedule"]:
        minute, hour = (int(part) for part in entry["cron"].split()[:2])
        start = monday.replace(hour=hour, minute=minute)
        assert last_evening_jakarta(start) == monday.date(), entry["cron"]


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
    # Secrets are read only through the secrets context, never written out
    # (MotherDuck on pipeline + signals; Telegram on signals + alert).
    assert text.count("secrets.") == sum(
        text.count(f"${{{{ secrets.{n} }}}}")
        for n in ("MOTHERDUCK_TOKEN", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
    )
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
    # Only the signal, trial and alert steps get any env (checked in their own tests).
    others = [s for s in steps(wf, "run") if s is not run[0]]
    assert all(
        "env" not in s
        for s in others
        if s.get("name")
        not in ("Send signals", "Track rules on trial", "Telegram alert")
    )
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
    assert wf["jobs"]["run"]["timeout-minutes"] == 90


def test_monthly_portfolio_runs_after_the_backtest():
    wf = load("monthly-backtest.yml")
    names = [s.get("name") for s in steps(wf, "run")]
    after = names.index("Run monthly backtest") + 1
    assert names[after] == "Run portfolio simulation"
    # Its own failure must not read as a failed backtest.
    hint = steps(wf, "run")[-1]["run"]
    assert "the backtest and the live list are already saved" in hint


def test_monthly_backtest_token_only_on_run_step_and_pins():
    text = (WORKFLOWS / "monthly-backtest.yml").read_text()
    wf = load("monthly-backtest.yml")
    names = ("Run monthly backtest", "Run portfolio simulation")
    run = [s for s in steps(wf, "run") if s.get("name") in names]
    assert [s["run"] for s in run] == [
        "uv run idx backtest --target prod",
        "uv run idx portfolio --target prod",
    ]
    for step in run:
        assert step["env"] == {"MOTHERDUCK_TOKEN": "${{ secrets.MOTHERDUCK_TOKEN }}"}
    assert "env" not in wf
    assert "env" not in wf["jobs"]["run"]
    assert all("env" not in s for s in steps(wf, "run") if s not in run)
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


def _step(name):
    found = [s for s in steps(load("daily.yml"), "run") if s.get("name") == name]
    assert len(found) == 1
    return found[0]


def test_daily_sends_signals_after_pipeline():
    names = [s.get("name") for s in steps(load("daily.yml"), "run")]
    assert names.index("Run daily pipeline") < names.index("Send signals")
    sig = _step("Send signals")
    assert sig["run"] == "uv run idx signals --target prod"
    assert sig["id"] == "signals"
    assert _step("Run daily pipeline")["id"] == "pipeline"


def test_trial_runs_after_the_digest_with_only_the_motherduck_token():
    names = [s.get("name") for s in steps(load("daily.yml"), "run")]
    assert names.index("Track rules on trial") == names.index("Send signals") + 1
    step = _step("Track rules on trial")
    assert step["run"] == "uv run idx trial --target prod"
    assert step["id"] == "trial"
    assert step["env"] == {"MOTHERDUCK_TOKEN": "${{ secrets.MOTHERDUCK_TOKEN }}"}
    assert "if" not in step  # only after the digest step succeeded


def test_telegram_secrets_only_on_signal_and_alert_steps():
    wf = load("daily.yml")
    assert _step("Send signals")["env"] == {
        "MOTHERDUCK_TOKEN": "${{ secrets.MOTHERDUCK_TOKEN }}",
        "TELEGRAM_BOT_TOKEN": "${{ secrets.TELEGRAM_BOT_TOKEN }}",
        "TELEGRAM_CHAT_ID": "${{ secrets.TELEGRAM_CHAT_ID }}",
        "DASHBOARD_URL": "${{ vars.DASHBOARD_URL }}",  # a variable, not a secret
    }
    allowed = {"Send signals", "Telegram alert"}
    for s in steps(wf, "run"):
        if s.get("name") not in allowed:
            assert "TELEGRAM" not in str(s.get("env", {}))
    assert "env" not in wf and "env" not in wf["jobs"]["run"]


def test_alert_step_runs_on_failure_without_motherduck_token():
    alert = _step("Telegram alert")
    # cancelled() too: a run that hits timeout-minutes is cancelled, not failed.
    assert alert["if"] == "failure() || cancelled()"
    assert "uv run idx alert --reason" in alert["run"]
    assert "steps.pipeline.outcome" in str(alert)
    assert "steps.signals.outcome" in str(alert)
    assert "steps.trial.outcome" in str(alert)
    assert set(alert["env"]) >= {"TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"}
    assert "MOTHERDUCK_TOKEN" not in str(alert)
    assert "TELEGRAM_BOT_TOKEN" in alert["env"]
    assert alert["env"]["TELEGRAM_BOT_TOKEN"] == "${{ secrets.TELEGRAM_BOT_TOKEN }}"
    assert alert["env"]["TELEGRAM_CHAT_ID"] == "${{ secrets.TELEGRAM_CHAT_ID }}"


def test_daily_keeps_failure_summary_last_and_headers_list_secrets():
    last = steps(load("daily.yml"), "run")[-1]
    assert last["name"] == "Summarise failure"
    text = (WORKFLOWS / "daily.yml").read_text()
    assert "secret   TELEGRAM_BOT_TOKEN" in text
    assert "secret   TELEGRAM_CHAT_ID" in text
    assert "docs/setup/telegram.md" in text
    assert "secrets." in text
    assert text.count("secrets.") == 7  # 1 pipeline + 3 signals + 1 trial + 2 alert


@pytest.mark.parametrize(
    ("pipeline", "signals", "trial", "args"),
    [
        ("failure", "skipped", "skipped", "price update or data checks"),
        ("success", "failure", "skipped", "signal step"),
        ("cancelled", "skipped", "skipped", "job timed out or was cancelled"),
        ("success", "cancelled", "skipped", "job timed out or was cancelled"),
        ("skipped", "skipped", "skipped", "setup"),
        # The digest is already out: the message must not say it may be missing.
        ("success", "success", "failure", "trial tracking|--digest-ok"),
        ("success", "success", "cancelled", "trial tracking|--digest-ok"),
    ],
)
def test_alert_reason_follows_step_outcomes(tmp_path, pipeline, signals, trial, args):
    # Run the step's script with a fake `uv` that prints its arguments.
    fake_uv = tmp_path / "uv"
    fake_uv.write_text('#!/bin/sh\nprintf "%s|" "$@"\n')
    fake_uv.chmod(0o755)
    out = subprocess.run(
        ["bash", "-e", "-c", _step("Telegram alert")["run"]],
        env={
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "PIPELINE_OUTCOME": pipeline,
            "SIGNALS_OUTCOME": signals,
            "TRIAL_OUTCOME": trial,
        },
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out == f"run|idx|alert|--reason|{args}|"


def test_dashboard_url_variable_only_on_the_signal_step():
    wf = load("daily.yml")
    for s in steps(wf, "run"):
        has = "DASHBOARD_URL" in str(s.get("env", {})) + str(s.get("run", ""))
        assert has == (s.get("name") == "Send signals")
    assert _step("Send signals")["env"]["DASHBOARD_URL"] == "${{ vars.DASHBOARD_URL }}"
    assert "secrets.DASHBOARD_URL" not in (WORKFLOWS / "daily.yml").read_text()
