"""Static checks on the GitHub Actions workflows.

We cannot run Actions locally, so these tests guard the properties that matter
most: the schedule, least privilege, and that the service-account key only ever
comes from a repository secret.
"""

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
    assert any(u.startswith("astral-sh/setup-uv@") for u in uses)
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
    assert wf["concurrency"]["group"] == "daily"
    assert wf["concurrency"]["cancel-in-progress"] is False
    assert wf["jobs"]["run"]["timeout-minutes"] == 45


def test_daily_uses_secret_not_inline_key():
    wf = load("daily.yml")
    auth = [
        s
        for s in steps(wf, "run")
        if s.get("uses", "").startswith("google-github-actions/auth@")
    ]
    assert len(auth) == 1
    assert auth[0]["with"]["credentials_json"] == "${{ secrets.GCP_SA_KEY }}"
    assert "private_key" not in (WORKFLOWS / "daily.yml").read_text()


def test_daily_runs_pipeline_with_vars():
    wf = load("daily.yml")
    run = [s for s in steps(wf, "run") if s.get("name") == "Run daily pipeline"]
    assert len(run) == 1
    assert run[0]["run"] == "uv run idx daily --target prod"
    assert run[0]["env"] == {
        "GCP_PROJECT_ID": "${{ vars.GCP_PROJECT_ID }}",
        "BQ_LOCATION": "${{ vars.BQ_LOCATION }}",
    }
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
