# Phase 5b: Dashboard — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A private, phone-first Streamlit dashboard (Today, Stock, Live vs
backtest, Strategies) that reads MotherDuck through a read-only share, with
links from each Telegram digest line to the stock's page.

**Architecture:** A self-contained `dashboard/` folder (its own
`requirements.txt`, no import of `idx_signal`). `queries.py` holds every SQL
query as a pure function over a DuckDB connection; `charts.py` builds Plotly
figures; `data.py` opens one cached connection (local warehouse file in
preview, the attached MotherDuck share in the cloud) and caches query
results; `app.py` + `pages/` render. Two small `idx` commands create the
share and check the app's access. The digest gains optional deep links.

**Tech Stack:** Streamlit (multipage `st.navigation`, `st.query_params`,
`AppTest`), Plotly, DuckDB/MotherDuck shares and service accounts, pandas,
pytest.

**Spec:** `docs/superpowers/specs/2026-12-09-phase-5b-dashboard-design.md`
(parents: `2026-12-08-phase-5a-signals-design.md`,
`2026-12-06-idx-data-platform-design.md`).

## Global Constraints

- The dashboard never writes: no `CREATE`, `INSERT`, `UPDATE`, `DELETE`,
  `DROP`, `ALTER`, `COPY` in `dashboard/` (a test scans for them; `ATTACH`
  of the share is the only setup statement).
- `dashboard/` never imports `idx_signal`; it depends only on
  `dashboard/requirements.txt` (streamlit, duckdb, pandas, plotly, pinned).
- Disclaimer verbatim on every page:
  `Strategy output based on past data. Not investment advice.` — a test
  asserts it equals `idx_signal.signals.digest.DISCLAIMER`.
- Backtest numbers are out-of-sample only (`fct_backtest_trade`,
  `fct_strategy_performance`, `backtest.*` as stored by phase 4).
- Phone first: `st.set_page_config(layout="centered")`, one column, tables
  with at most 5 visible columns, charts ≤ 400 px tall, Plotly
  `displayModeBar=False`, `dragmode="pan"`.
- Cache: one connection per process (`st.cache_resource`); query results
  `st.cache_data(ttl=6 * 3600)`.
- "Too few trades to judge" below **10** live closed trades.
- Qualification threshold shown on the stock page: **15** out-of-sample trades
  (phase 4 rule), kept as `MIN_PAIR_TRADES = 15` in `dashboard/queries.py`
  with a test comparing it to the `min_pair_trades` var in
  `transform/dbt_project.yml`.
- Secrets never printed or committed: Streamlit secrets keys
  `motherduck_token`, `share_url`; Keychain service
  `idx-signal-dashboard-token`.
- Public output (Actions logs, step summary) shows no tickers.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  `uv run ruff format --check`, `uv run ruff check`, `uv run pytest -q` pass
  after every task.

## Review Focus

1. **A ticker in the URL that does not exist / is lowercase / is missing**:
   friendly message plus the search box, never a traceback. **[RF 1]**
2. **A stock with no backtest trades and no signals** (most of ~900): the
   page still shows the chart and "no out-of-sample trades". **[RF 2]**
3. **Empty signals tables** (first days after go-live, no digest yet): Today
   says "No digest yet", Live vs backtest says "No closed live trades yet".
   **[RF 3]**
4. **The app token can write somewhere**: `idx dashboard-check` must prove a
   write to the shared database fails. **[RF 4]**
5. **Digest links**: `DASHBOARD_URL` with or without trailing slash, tickers
   needing escaping, unset variable → digest identical to 5a. **[RF 5]**

---

### Task 1: Dashboard skeleton, connection and preview

**Files:**
- Create: `dashboard/app.py`, `dashboard/data.py`, `dashboard/common.py`,
  `dashboard/pages/today.py`, `dashboard/pages/stock.py` (stubs that render a
  heading, the disclaimer and, on Stock, the `ticker` query parameter),
  `dashboard/requirements.txt`, `dashboard/README.md` (one paragraph: run
  locally)
- Modify: `pyproject.toml` (dev group: `streamlit`, `plotly`; ruff/pytest
  config so `dashboard/` is linted and `tests/dashboard/` is collected)
- Create: `tests/dashboard/conftest.py` (puts `dashboard/` on `sys.path`, so
  tests import `data`, `common`, `queries`, `charts` as top-level modules,
  exactly as Streamlit does when running `app.py`), `tests/dashboard/test_skeleton.py`

**Interfaces:**
- `common.DISCLAIMER: str`; `common.footer(data_end: date | None) -> None`
  (renders disclaimer and "Data up to <Mon 8 Dec 2026>").
- `data.connect() -> duckdb.DuckDBPyConnection` (cached resource):
  - if env `IDX_DASHBOARD_DB` is set → `duckdb.connect(path, read_only=True)`;
    the database's schemas are used as-is (alias `idx` via
    `ATTACH ... AS idx (READ_ONLY)` so queries always say `idx.marts...`);
  - else MotherDuck: `duckdb.connect("md:", config={"motherduck_token":
    st.secrets["motherduck_token"]})`, then
    `ATTACH '<st.secrets["share_url"]>' AS idx`; any `duckdb.Error` →
    `st.error("Cannot reach the data right now.")` + `st.stop()` (never the
    driver text).
- `data.run(query_fn, *args)` → cached (`st.cache_data(ttl=6*3600)`) call of
  `query_fn(connect(), *args)`; cache key = function name + args.
- `app.py`: `st.set_page_config(page_title="IDX signals", layout="centered")`,
  `st.navigation([st.Page("pages/today.py", title="Today", url_path="today", default=True), st.Page("pages/stock.py", title="Stock", url_path="stock")])` — pages 3–4 added in Task 5.
- `requirements.txt`: exact versions of streamlit, duckdb, pandas, plotly
  matching `uv.lock` where present.

- [ ] **Step 1: Tests**

```python
def test_disclaimer_matches_digest():
    from idx_signal.signals.digest import DISCLAIMER as D
    import common

    assert common.DISCLAIMER == D


def test_dashboard_does_not_import_idx_signal():
    for path in Path("dashboard").rglob("*.py"):
        assert "idx_signal" not in path.read_text()


def test_dashboard_has_no_write_sql():  # [RF 4]
    words = re.compile(r"\b(CREATE|INSERT|UPDATE|DELETE|DROP|ALTER|COPY)\b", re.I)
    for path in Path("dashboard").rglob("*.py"):
        assert not words.search(path.read_text()), path


def test_requirements_are_pinned():
    lines = [
        l
        for l in Path("dashboard/requirements.txt").read_text().splitlines()
        if l and not l.startswith("#")
    ]
    assert {l.split("==")[0].lower() for l in lines} >= {
        "streamlit",
        "duckdb",
        "pandas",
        "plotly",
    }
    assert all("==" in l for l in lines)


def test_stock_stub_reads_ticker(fixture_db, monkeypatch):  # AppTest
    monkeypatch.setenv("IDX_DASHBOARD_DB", str(fixture_db))
    at = AppTest.from_file("dashboard/pages/stock.py")
    at.query_params["ticker"] = "AAAA"
    at.run()
    assert not at.exception and any("AAAA" in m.value for m in at.markdown)
    assert any(common.DISCLAIMER in c.value for c in at.caption + at.markdown)
```

`fixture_db`: a session fixture in `tests/dashboard/conftest.py` that builds a
tiny DuckDB file with the schemas `marts`, `backtest`, `signals` and the
columns the dashboard reads (hand-written rows; reuse column lists from
`fct_daily_price`, `dim_company`, `fct_strategy_performance`,
`fct_backtest_trade`, `fct_signal`, `backtest.runs/fold_params/chance_baseline`,
`signals.digests`). Later tasks extend it.

- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS; also
  `IDX_DASHBOARD_DB=data/warehouse.duckdb uv run streamlit run dashboard/app.py`
  starts (manual smoke; note the result in the report).
- [ ] **Step 5:** Commit `feat(dashboard): skeleton app, read-only connection and local preview`.

---

### Task 2: Share tooling and setup guide

**Files:**
- Create: `src/idx_signal/dashboard_access.py`
- Modify: `src/idx_signal/cli.py` (commands `dashboard-share`, `dashboard-check`)
- Create: `docs/setup/dashboard.md`
- Test: `tests/test_dashboard_access.py`

**Interfaces:**
- `SHARE_NAME = "idx_signal_dashboard"`.
- `create_share(con, grantee: str) -> str` — runs
  `CREATE SHARE IF NOT EXISTS idx_signal_dashboard FROM idx_signal (ACCESS RESTRICTED, VISIBILITY HIDDEN, UPDATE AUTOMATIC)`
  and `GRANT READ ON SHARE idx_signal_dashboard TO <grantee>` (grantee
  validated `^[A-Za-z0-9_.@-]+$` before interpolation), returns the share
  URL (`md:_share/...`). Builder verifies the exact MotherDuck syntax against
  the current docs and records the doc URL in a comment.
- `check_access(con, share_url: str) -> AccessReport` with fields
  `can_read: bool, latest_price_date: date | None, latest_digest_date:
  date | None, write_blocked: bool`. The write probe tries
  `CREATE TABLE idx.main.__probe(x INT)` on the attached share and expects a
  `duckdb.Error` (this probe lives in `src/`, not `dashboard/`).
- CLI: `idx dashboard-share --grantee NAME` (owner's token via
  `MOTHERDUCK_TOKEN`; prints only the share URL), `idx dashboard-check`
  (app token via `MOTHERDUCK_TOKEN`, share URL via `--share-url`; prints the
  report; exit 1 unless `can_read and write_blocked`). Errors print class
  names only.
- `docs/setup/dashboard.md` (owner, step by step, same style and token rules
  as `docs/setup/telegram.md`): create the service account in MotherDuck's
  UI, create its token, store it with the `read -rs` → `security -i` method
  (service `idx-signal-dashboard-token`), run `idx dashboard-share`, run
  `idx dashboard-check` with the app token, deploy on Streamlit Community
  Cloud (private repo → private app; entrypoint `dashboard/app.py`; Python
  3.13 in advanced settings; secrets `motherduck_token` and `share_url`
  pasted into the secrets box), invite viewers, set repository variable
  `DASHBOARD_URL` (`gh variable set DASHBOARD_URL`), the **phone checklist**
  (from Telegram, tap a stock link while signed out; sign in with Google in
  Telegram's browser and in the normal browser; note what happens), where to
  watch MotherDuck compute usage, and that idle apps sleep.

- [ ] **Step 1: Tests** (in-memory DuckDB stands in for MotherDuck; SQL
  strings captured through a thin fake connection)

```python
def test_create_share_sql_and_grant(fake_con):
    url = create_share(fake_con, "svc_dashboard")
    assert any("CREATE SHARE IF NOT EXISTS idx_signal_dashboard" in s and "ACCESS RESTRICTED" in s and "UPDATE AUTOMATIC" in s for s in fake_con.sql)
    assert any("GRANT READ ON SHARE idx_signal_dashboard TO svc_dashboard" in s for s in fake_con.sql)
    assert url.startswith("md:_share/")
def test_grantee_is_validated(): pytest.raises(ValueError, create_share, fake_con, "x; DROP")
def test_check_access_reports_blocked_write(tmp_path):  # [RF 4] read-only attached file
    report = check_access(con_with_readonly_attach, str(db))
    assert report.can_read and report.write_blocked and report.latest_price_date == date(2026, 12, 4)
def test_check_access_flags_writable(tmp_path):  # attached read-write -> write_blocked False -> CLI exit 1
def test_cli_check_prints_no_token(monkeypatch, capsys): ...
```

- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat(dashboard): share and access-check commands, setup guide`.

> **CHECKPOINT (owner, before Task 3):** the owner follows
> `docs/setup/dashboard.md` with the skeleton: service account, share,
> `idx dashboard-check` passes, private deploy, phone checklist. The
> controller reads the results. If the share or service account is not
> possible on Lite, or deep links fail with no acceptable fallback (design
> doc, "Spike first"), stop and ask the owner. Otherwise record which
> fallback applies and continue.

---

### Task 3: Queries

**Files:**
- Create: `dashboard/queries.py`
- Modify: `tests/dashboard/conftest.py` (richer fixture rows)
- Test: `tests/dashboard/test_queries.py`

**Interfaces** (all `(con, ...) -> pd.DataFrame` unless noted; SQL reads only
`idx.marts.*`, `idx.backtest.*`, `idx.signals.digests`; parameters via `?`):
- `MIN_PAIR_TRADES = 15`; `LIVE_MIN_TRADES = 10`.
- `data_end(con) -> date | None` — max IHSG date in `fct_daily_price`.
- `latest_digest_day(con) -> date | None` — max `signals.digests.trading_date`
  (None if the table is missing or empty).
- `companies(con)` — ticker, name, board, is_delisted,
  is_special_monitoring; IHSG excluded; ordered by ticker.
- `today_rows(con, day)` — `fct_signal` rows: `section` ∈ `new` (status
  signalled, signal_date = day), `exit` (status exit_signalled), `open`
  (status open); columns ticker, strategy, params_key, days_held,
  return_to_date, liquidity_label, oos_trades, win_rate, mean_net, section.
- `prices(con, ticker, start: date | None)` — date, open/high/low/close
  `_traded`, has_trade; ordered by date.
- `backtest_trades(con, ticker)` — strategy, params_key, fold, entry_date,
  entry_price, exit_date, exit_price, exit_reason, net_return.
- `live_signals(con, ticker)` — all `fct_signal` rows for the ticker,
  newest signal_date first.
- `pair_stats(con, ticker)` — `fct_strategy_performance` for the ticker plus
  `qualification_reason`: `qualified` / `too few trades (<15)` /
  `mean return not above 0` / `strategy not profitable overall`.
- `live_vs_backtest(con)` — per strategy: live_closed, live_win_rate,
  live_mean_net (closed rows), quoted_mean_net and quoted_win_rate
  (trade-weighted from each row's `oos_trades`, `win_rate`, `mean_net`),
  open_positions, `enough = live_closed >= 10`.
- `strategy_summary(con)` — per strategy: pooled OOS mean net (closed trades
  of `fct_backtest_trade`), pairs_tested, pairs_qualifying (`may_signal`),
  chance_pairs (mean of `backtest.chance_baseline.pairs_qualified`),
  grid size (from `backtest.runs.grid_sizes` JSON).
- `fold_params(con)` — strategy, fold, params_key (live fold last).
- `coverage(con)` — one row from `backtest.runs`: data_end, stocks_tested,
  delisted_included, delisted_without_prices, board_history_unknown.

- [ ] **Step 1: Tests** — one per function, asserting exact rows from the
  fixture; plus **[RF 1]** `prices(con, "ZZZZ", None).empty`,
  **[RF 2]** a stock without trades → empty `backtest_trades` and
  `pair_stats`, **[RF 3]** empty `signals.digests` → `latest_digest_day` is
  None and `live_vs_backtest` is empty; `MIN_PAIR_TRADES` equals the
  `min_pair_trades` var in `transform/dbt_project.yml`; a ticker with a quote
  (`"A'B"`) is passed as a parameter (no SQL error).
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Commit `feat(dashboard): read-only queries`.

---

### Task 4: Charts

**Files:** Create `dashboard/charts.py`; Test `tests/dashboard/test_charts.py`

**Interfaces:**
- `price_chart(prices: DataFrame, trades: DataFrame, signals: DataFrame, strategy: str | None) -> go.Figure`
  — candlesticks (traded prices, rows with `has_trade` only), entry markers
  (triangle-up) and exit markers (triangle-down), green for net_return > 0,
  red otherwise, grey for open; backtest and live in separate legend
  groups; `strategy` filters both; layout: height 380, `dragmode="pan"`,
  range-selector buttons 3M/1Y/All, default view last 12 months,
  `xaxis.rangebreaks` hiding weekends.
- `live_vs_backtest_chart(df) -> go.Figure` — grouped bars live mean vs
  quoted mean per strategy, height 300.
- `CHART_CONFIG = {"displayModeBar": False, "scrollZoom": True}`.

- [ ] **Step 1: Tests** — trace counts and types for a fixture with 2
  backtest trades (1 win, 1 loss) and 1 open live signal; strategy filter
  drops the other strategy's markers; empty trades/signals → only the
  candlestick trace **[RF 2]**; height and dragmode set.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Commit `feat(dashboard): price and comparison charts`.

---

### Task 5: Pages

**Files:**
- Modify: `dashboard/app.py` (four pages: today, stock, live, strategies),
  `dashboard/pages/today.py`, `dashboard/pages/stock.py`
- Create: `dashboard/pages/live.py`, `dashboard/pages/strategies.py`
- Test: `tests/dashboard/test_pages.py` (AppTest against `fixture_db`)

**Behaviour** (design doc "Pages"; each page ends with `common.footer`):
- **Today:** header "Signals for <day>"; three short sections (New entries,
  Exits, Open positions), each row a link `stock?ticker=X&strategy=Y`
  (`st.page_link` or markdown link) with record and liquidity label; empty
  → "No digest yet" **[RF 3]**.
- **Stock:** `ticker` from `st.query_params` (upper-cased, stripped);
  unknown or missing → info message + search selectbox
  ("TICKER — Name") which sets the query param **[RF 1]**; header with
  flags (special monitoring / delisted / board history unknown); strategy
  selector (default from `strategy` param, else "All"); chart; per-strategy
  stats table (≤5 columns visible: strategy, trades, win, mean, status
  label) with an expander for the rest (median, drawdown, exposure, B&H,
  IHSG); live signals list; "no out-of-sample trades" when none **[RF 2]**;
  a placeholder heading "Business profile — coming in phase 6" is NOT added
  (YAGNI).
- **Live vs backtest:** table + chart from `live_vs_backtest`; rows with
  `enough` False show "too few trades to judge"; empty → "No closed live
  trades yet" **[RF 3]**.
- **Strategies:** per-strategy cards (pooled mean, tested, qualifying vs
  chance, grid size), fold-params table, survivorship warning from
  `coverage`.

- [ ] **Step 1: Tests** — every page renders without exception on the
  fixture and on an empty-signals fixture; disclaimer present on each;
  Stock with `ticker=aaaa` shows AAAA; `ticker=ZZZZ` shows the info message
  and the selectbox; Today rows contain links with `ticker=`; Live shows
  "too few trades to judge" for a strategy with 2 closed trades.
- [ ] **Step 2–4:** FAIL → implement → PASS; manual preview on the laptop
  warehouse in a narrow browser window (~390 px) — note in the report.
- [ ] **Step 5:** Commit `feat(dashboard): today, stock, live and strategies pages`.

---

### Task 6: Digest deep links

**Files:**
- Modify: `src/idx_signal/signals/digest.py` (`build_digest(..., dashboard_url: str | None = None)`),
  `src/idx_signal/signals/run.py` (pass through), `src/idx_signal/cli.py`
  (read env `DASHBOARD_URL`), `.github/workflows/daily.yml` (signal step env
  `DASHBOARD_URL: ${{ vars.DASHBOARD_URL }}`)
- Test: `tests/test_signals_digest.py`, `tests/test_signals_run.py`,
  `tests/test_workflows.py` (append)

**Interfaces:** with `dashboard_url`, each New-entries and Exits line ends
with ` <a href="{base}/stock?ticker={T}&amp;strategy={S}">chart</a>` where
`base = dashboard_url.rstrip("/")` and T, S are URL-encoded
(`urllib.parse.quote`) and the whole href is `html.escape`d. Without it the
text is byte-identical to today's. `--resend` is unaffected (stored text).

- [ ] **Step 1: Tests** — link present and well-formed; trailing slash
  handled; `A&B`-style values encoded **[RF 5]**; `None` → identical output
  to the current function (compare with a stored expected string); split
  still respects 4,096; workflow passes `vars.DASHBOARD_URL` to the signal
  step only.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Commit `feat(signals): link digest lines to the dashboard`.

---

### Task 7: Docs

**Files:** Create `docs/study/phase-5b.md`; Modify `README.md`,
`docs/setup/dashboard.md` (final cache/usage notes and checkpoint
findings).

- Study guide in the style of `docs/study/phase-5a.md`: what was built; file
  walk; why live reads + share + service account (and why not read-scaling
  tokens: not on Lite); why a separate `requirements.txt`; caching and the
  compute budget; phone-first choices; how the honesty page compares with
  what was quoted; testing with AppTest; 5–10 interview Q&As. Aggregate
  numbers only.
- [ ] Write; `uv run ruff format --check && uv run ruff check && uv run pytest -q`;
  commit `docs: phase 5b setup and study guides`.
