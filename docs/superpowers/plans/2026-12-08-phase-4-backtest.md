# Phase 4 Backtest Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An in-house IDX backtesting engine with five strategies, rolling
walk-forward evaluation, qualification and a chance baseline, results stored
in the warehouse (dev DuckDB and MotherDuck), refreshed monthly by GitHub
Actions, plus a Markdown demo report and a study guide.

**Architecture:** A new package `src/idx_signal/backtest/` reads
`marts.fct_daily_price` and `marts.dim_company` through one DuckDB
connection into pandas, simulates trades per strategy × stock × parameter set
with IDX rules from a CSV rules table, picks parameters per fold on earlier
years only, and writes results to schema `backtest` in one transaction. dbt
models tagged `backtest` turn those tables into `fct_backtest_trade` and
`fct_strategy_performance`. The daily build excludes that tag; the backtest
command builds only it.

**Tech Stack:** Python 3.13, pandas, numpy, DuckDB, dbt-duckdb, Typer,
GitHub Actions, MotherDuck (same as phases 1–3). No backtesting libraries.

**Spec:** `docs/superpowers/specs/2026-12-08-phase-4-backtest-design.md`
(phase 4 decisions), under the parent spec
`docs/superpowers/specs/2026-12-06-idx-data-platform-design.md`.

## Global Constraints

- **No look-ahead:** a decision on day *t* uses data up to *t*'s close only;
  entry is at *t+1*'s open (`open_traded`).
- Indicators use `adj_open/adj_high/adj_low/adj_close` and `volume`; fills,
  lots, ticks and limits use `open_traded`/`close_traded`; trade return is
  `adj` price ratio between the fill days, applied to the rupiah invested
  after lot rounding.
- Fees: buy 0.15%, sell 0.25% (config, from the rules table).
- Lot: 100 shares. Position: IDR 10,000,000 (config `BACKTEST_POSITION_IDR`).
- Ticks: Rp1 < 200, Rp2 < 500, Rp5 < 2,000, Rp10 < 5,000, Rp25 ≥ 5,000.
- Liquidity: skip if position > 5% of the 20-day average `value_traded`
  measured up to day *t* (config `BACKTEST_MAX_ADV_SHARE = 0.05`).
- Buy no-fill: *t+1* open ≥ ARA price → dropped, counted. Sell no-fill: open ≤
  ARB price → retried next traded day. No-trade day (`has_trade` false): buy
  dropped and counted; sell waits. Never trades again → close at last traded
  close, flag `forced_exit`.
- One open position per strategy × stock. Time stop: 20 trading days. Long
  only.
- Data starts **2021-12-01** (`config.BACKFILL_START`). Folds: test years
  2023, 2024, 2025, 2026 (year to date); tune on all earlier data
  (expanding). Plus fold `live` tuned on all data to the run date.
- Tuning target: mean net return per trade, pooled across stocks, ≥ 30
  tuning trades to be eligible; ties → more trades wins. Tuning trades open at
  the fold boundary are force-closed at the last close before the boundary.
- Qualification over out-of-sample trades excluding `open_at_end`: pair ≥ 15
  trades and mean net > 0; strategy pooled mean net > 0.
- Chance baseline: per the design doc, 20 repeats, fixed seeds 0–19.
- Board: main-board rules for all history; current board Akselerasi or
  Pemantauan Khusus → flagged `board_history_unknown`. IHSG (`is_index`) is
  never traded.
- Results tables in schema `backtest`; each run replaces all rows in one
  transaction. Report files go to `data/reports/` (git-ignored). Actions
  summary shows counts only.
- Never print the MotherDuck token; reuse `cloud.connect()` and its error
  handling. Never disable SSL. Never commit `data/` or secrets.
- Code is studied by the owner: plain readable code, comments on *why*, a
  docstring per module. Full run must fit a GitHub Actions job (target < 20
  minutes; workflow `timeout-minutes: 45`).
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Look-ahead through pandas:** `rolling`, `shift` and `max` windows that
   include day *t+1* (e.g. Donchian using today's high in "highest high of n
   days" and then comparing today's close to it is fine; using tomorrow's is
   not). Pinned by the per-strategy truncation test in Task 4.
2. **Tuning leaking test-year prices** via trades that exit after the fold
   boundary. Pinned by the force-close test in Task 5.
3. **Split during a hold:** shares computed on traded prices, return on
   adjusted prices; a 1:2 split mid-hold must not look like −50%. Task 3 test.
4. **Delisted stock with an open position:** must end as `forced_exit`, never
   hang or drop silently. Task 3 test.
5. **The daily job must not break** when backtest tables don't exist yet
   (fresh MotherDuck, CI): daily `dbt build` excludes `tag:backtest`. Task 6
   test.

---

### Task 1: IDX rules table

**Files:**
- Create: `seeds/idx_trading_rules.csv`
- Create: `src/idx_signal/backtest/__init__.py`, `src/idx_signal/backtest/rules.py`
- Modify: `src/idx_signal/config.py` (add `BACKTEST_POSITION_IDR = 10_000_000`,
  `BACKTEST_MAX_ADV_SHARE = 0.05`, `BACKTEST_TIME_STOP_DAYS = 20`,
  `LOT_SIZE = 100`)
- Test: `tests/test_backtest_rules.py`

**Interfaces:**
- Produces:
  - `Rules.load(path: Path | None = None) -> Rules` (default
    `seeds/idx_trading_rules.csv`)
  - `Rules.buy_fee(day: date) -> float`, `Rules.sell_fee(day: date) -> float`
  - `tick_size(price: float) -> int`
  - `round_to_tick(price: float, direction: Literal["down", "up"]) -> float`
  - `Rules.ara_price(prev_close: float, day: date) -> float`,
    `Rules.arb_price(prev_close: float, day: date) -> float` (rounded to tick
    toward the previous close, as IDX does)

CSV layout: one row per (rule, valid_from, valid_to, board, price_min,
price_max, value), `valid_to` blank = open-ended. Rules: `buy_fee`,
`sell_fee`, `ara_pct`, `arb_pct`. Board `*` = all boards (only `*` rows are
used in phase 4, the column exists for later).

- [ ] **Step 1: Research and cite the ARA/ARB history from 2021-12-01 to
  today** from IDX announcements (Keputusan Direksi / press releases):
  symmetric ARA bands by price, the 7% ARB of 2020, and the 2023 staged
  restoration (dates and percentages). Use WebSearch/WebFetch; put the source
  URL and announcement number in a comment block at the top of the CSV
  (lines starting with `#`, skipped on load). If a date cannot be confirmed,
  use the best-sourced value, mark the row `# unverified`, and report it.
- [ ] **Step 2: Write failing tests**

```python
def test_tick_size_bands():
    assert [tick_size(p) for p in (199, 200, 498, 500, 1995, 2000, 4990, 5000)] == [
        1,
        2,
        2,
        5,
        5,
        10,
        10,
        25,
    ]


def test_fees_default():
    r = Rules.load()
    assert (
        r.buy_fee(date(2024, 5, 2)) == 0.0015 and r.sell_fee(date(2024, 5, 2)) == 0.0025
    )


def test_ara_rounds_down_to_tick():
    r = Rules.load()
    # 1,000 * 1.25 = 1,250 is on the Rp5 grid; 1,003 * 1.25 = 1,253.75 -> 1,250
    assert r.ara_price(1000, date(2024, 5, 2)) == 1250
    assert r.ara_price(1003, date(2024, 5, 2)) == 1250


def test_arb_uses_rule_in_force_on_that_day():
    r = Rules.load()
    # values from the researched CSV; one assertion per regime (before and after each 2023 step)
    ...
```

  The last test asserts the researched percentages on one date inside each
  regime; the implementer fills the exact dates and values from Step 1.
- [ ] **Step 3: Run** `uv run pytest tests/test_backtest_rules.py -v`, expect
  FAIL (module missing).
- [ ] **Step 4: Implement** `rules.py` (pandas read of the CSV, interval
  lookup by date and price; ARA rounds **down** to tick, ARB rounds **up** to
  tick, both toward the previous close).
- [ ] **Step 5: Run** tests, expect PASS; `uv run ruff check && uv run ruff format --check`.
- [ ] **Step 6: Commit** `feat: IDX trading rules table for the backtester`.

### Task 2: Price loading

**Files:**
- Create: `src/idx_signal/backtest/data.py`
- Test: `tests/test_backtest_data.py`

**Interfaces:**
- Consumes: a DuckDB connection with `marts.fct_daily_price` and
  `marts.dim_company` (dev: `warehouse.connect()`; prod: `cloud.connect()`).
- Produces:
  - `load_prices(con) -> dict[str, pd.DataFrame]`: one frame per stock ticker
    (no IHSG), sorted by date, index = 0..n−1, columns `date,
    trading_day_index, open_traded, close_traded, adj_open, adj_high,
    adj_low, adj_close, volume, value_traded, has_trade, adv20` where `adv20`
    is the mean `value_traded` of the 20 rows ending **at** that row (min 20
    rows, else NaN).
  - `load_ihsg(con) -> pd.DataFrame` (`date, adj_close`).
  - `load_companies(con) -> pd.DataFrame` (`ticker, board, is_delisted,
    has_prices, board_history_unknown`).

- [ ] **Step 1: Failing tests** using a temp DuckDB file with hand-made
  `marts.fct_daily_price` and `marts.dim_company` tables:
  `test_load_prices_excludes_index_and_sorts`,
  `test_adv20_uses_only_past_and_today` (row 19 = mean of rows 0..19, row 18
  is NaN), `test_board_history_unknown_flag` (Akselerasi and Pemantauan
  Khusus → True, Utama → False, NULL → False).
- [ ] **Step 2: Run, expect FAIL. Step 3: implement** (one SQL query, then
  `groupby('ticker')`). **Step 4: Run, expect PASS. Step 5: Commit**
  `feat: load prices and companies for the backtester`.

### Task 3: Trade simulation engine

**Files:**
- Create: `src/idx_signal/backtest/engine.py`
- Test: `tests/test_backtest_engine.py`

**Interfaces:**
- Consumes: `Rules` (Task 1), a price frame from `load_prices` (Task 2).
- Produces:
  - `@dataclass Trade`: `ticker, entry_signal_date, entry_date,
    entry_price (traded), shares, exit_signal_date, exit_date, exit_price
    (traded), exit_reason ("signal" | "time_stop" | "forced_exit" |
    "open_at_end" | "fold_end"), holding_days, gross_return, net_return,
    entry_idx, exit_idx`
  - `@dataclass SkipCounts`: `ara_no_fill, liquidity, zero_lots,
    no_trade_day` (ints; `__add__` supported)
  - `simulate(prices: pd.DataFrame, entries: np.ndarray[bool], exits:
    np.ndarray[bool], rules: Rules, *, time_stop: int = 20, end_idx: int |
    None = None, end_reason: str = "open_at_end") -> tuple[list[Trade],
    SkipCounts]`. `end_idx` (inclusive) is the last row the simulation may
    use; a position still open there closes at that row's close with
    `end_reason` (used for `fold_end` in Task 5).
  - `net_return = (1 − buy_fee) × (1 − sell_fee) × adj_exit / adj_entry − 1`
    where `adj_entry`/`adj_exit` are the adjusted prices on the fill rows
    (open for fills at the open, close for closes at the close).

The loop walks entry signals, not every day: find the next signal, the next
row, apply fill rules, then search forward for the exit (signal, time stop
counted in trading rows, ARB retry, no-trade waits, data end). Keep it a
plain readable loop with comments.

- [ ] **Step 1: Failing tests**, each on a tiny hand-made frame with the
  expected numbers written out in the test:
  - `test_entry_at_next_open_and_fees` (net return by hand)
  - `test_lot_rounding` (price 3,370 → 2,900 shares; price 120,000 → 0 lots
    → `zero_lots` +1, no trade)
  - `test_buy_at_ara_not_filled` and `test_sell_at_arb_retried_next_day`
  - `test_liquidity_skip_uses_adv_up_to_signal_day`
  - `test_time_stop_after_20_trading_days`
  - `test_one_position_at_a_time` (second entry signal ignored)
  - `test_no_trade_day_buy_dropped_sell_waits`
  - `test_split_during_hold_not_a_loss` (traded price halves, adjusted
    doesn't → net return ≈ adj move minus fees)
  - `test_delisted_mid_hold_forced_exit` (no traded rows after day k → exit
    at last traded close, `forced_exit`)
  - `test_open_at_end_flag` and `test_end_idx_closes_with_given_reason`
- [ ] **Step 2: Run, expect FAIL. Step 3: implement. Step 4: Run, expect
  PASS + ruff. Step 5: Commit** `feat: IDX trade simulation engine`.

### Task 4: Strategy library

**Files:**
- Create: `src/idx_signal/backtest/strategies/__init__.py` (registry
  `STRATEGIES: dict[str, type[Strategy]]`), `base.py`, `ma_cross.py`,
  `rsi_reversion.py`, `donchian.py`, `bollinger.py`, `volume_spike.py`
- Test: `tests/test_backtest_strategies.py`

**Interfaces:**
- Produces:
  - `class Strategy` (base): class attrs `name: str`, `grid:
    list[dict]`; `__init__(self, **params)`; `signals(self, prices:
    pd.DataFrame) -> tuple[np.ndarray, np.ndarray]` returning boolean
    `entries, exits` aligned to `prices` rows; `params_key(self) -> str`
    (stable, e.g. `"fast=10,slow=50"`).
  - Rules per strategy: the design doc's table. Grids 10–20 sets each,
    chosen by the implementer and documented in each file's docstring.
    `volume_spike`'s exit is "after h days", so it returns all-False exits
    with `h` passed as its own time stop: add `Strategy.time_stop(self) ->
    int` (default 20; volume_spike returns `h`).

- [ ] **Step 1: Failing tests:**
  - `test_registry_has_five_strategies`
  - `test_grid_sizes_between_10_and_20`
  - one behaviour test per strategy on a crafted series (e.g. MA cross: a
    series that crosses up on row 60 → `entries[60]` True and nowhere else)
  - **`test_no_look_ahead[<strategy>]`** (parametrized over every strategy
    and its first grid set): compute signals on a 400-row random-walk frame
    (fixed seed); then for cut points k in (150, 250, 399) compute signals on
    `prices.iloc[:k+1]` and assert they equal the full-frame signals on rows
    0..k.
- [ ] **Step 2: Run, expect FAIL. Step 3: implement** (pandas
  rolling/ewm; RSI = Wilder's smoothing, documented). **Step 4: PASS +
  ruff. Step 5: Commit** `feat: five backtest strategies`.

### Task 5: Walk-forward, tuning, qualification and chance baseline

**Files:**
- Create: `src/idx_signal/backtest/walkforward.py`,
  `src/idx_signal/backtest/baseline.py`
- Test: `tests/test_backtest_walkforward.py`, `tests/test_backtest_baseline.py`

**Interfaces:**
- Consumes: `simulate`, `Trade`, `SkipCounts` (Task 3), `STRATEGIES` (Task 4),
  `load_prices`/`load_companies` (Task 2), `Rules` (Task 1).
- Produces:
  - `folds(first_date: date, last_date: date) -> list[Fold]`, `Fold(name:
    str, tune_start: date, tune_end: date, test_start: date | None,
    test_end: date | None)`: names `"2023"`, `"2024"`, `"2025"`, `"2026"` (only
    years that have data) and `"live"` (tune to `last_date`, no test).
  - `run_walkforward(prices: dict[str, pd.DataFrame], companies:
    pd.DataFrame, rules: Rules, strategies=STRATEGIES) -> BacktestResult`
    with fields:
    - `trades: pd.DataFrame` (out-of-sample trades: Trade fields + `strategy,
      fold, params_key`)
    - `fold_params: pd.DataFrame` (`strategy, fold, params_key, sets_tried,
      sets_eligible, tune_trades, tune_mean_net`)
    - `skips: pd.DataFrame` (`strategy, ticker, fold, ara_no_fill, liquidity,
      zero_lots, no_trade_day`)
    - `coverage: dict` (`stocks_tested, delisted_included,
      delisted_without_prices, board_history_unknown`)
  - `qualify(trades: pd.DataFrame) -> pd.DataFrame` (`strategy, ticker,
    trades, mean_net, pair_qualified, strategy_qualified`), excluding
    `open_at_end`.
  - `chance_baseline(trades, prices, rules, repeats=20) -> pd.DataFrame`
    (`strategy, repeat, pairs_qualified`).

Approach: for each strategy × grid set × stock, compute signals once and
simulate once over the full history (for the out-of-sample trades of the
chosen set) and once per fold with `end_idx` at the fold's tune end and
`end_reason="fold_end"` (for tuning stats). Tuning trades = entry in
`[tune_start, tune_end]`. Out-of-sample trades for fold Y = trades from the
full-history simulation of Y's chosen set with entry date in year Y. Note
the cost: grid × stocks × (folds + 1) simulations; if Task 7's dev run is
too slow, cache signals per (strategy, set, ticker) and simulate only from
the first relevant row.

- [ ] **Step 1: Failing tests** with 2–3 synthetic stocks over 2021-12 →
  2025-06 and a toy strategy registry (two fake strategies with 2 sets each,
  whose signals are fixed arrays):
  - `test_folds_from_data_range` (2021-12-01 → 2025-06-30 gives 2023, 2024,
    2025, live)
  - `test_tuning_never_uses_test_year_prices` (change every price in 2024
    and later; fold 2024's chosen set and tune stats are unchanged)
  - `test_tuning_trade_force_closed_at_fold_end` (exit_reason `fold_end`)
  - `test_eligibility_needs_30_trades` and `test_tie_prefers_more_trades`
  - `test_oos_trades_assigned_by_entry_year`
  - `test_qualify_thresholds_and_excludes_open_at_end`
  - `test_index_never_traded` and coverage counts
  - baseline: `test_baseline_is_deterministic` (same seed → same counts),
    `test_baseline_keeps_holding_lengths_and_trade_counts` (before filters),
    `test_baseline_random_dates_within_test_years`
- [ ] **Step 2: FAIL. Step 3: implement. Step 4: PASS + ruff. Step 5:
  Commit** `feat: walk-forward tuning, qualification and chance baseline`.

### Task 6: Results storage and dbt marts

**Files:**
- Create: `src/idx_signal/backtest/store.py`
- Create: `transform/models/backtest/_backtest.yml` (sources `backtest.*` +
  model docs/tests), `transform/models/backtest/fct_backtest_trade.sql`,
  `transform/models/backtest/fct_strategy_performance.sql`
- Modify: `transform/dbt_project.yml` (folder `backtest`: `+materialized:
  table`, `+schema: marts`, `+tags: ["backtest"]`)
- Modify: `src/idx_signal/pipeline.py:114` and `src/idx_signal/cli.py:193,290`
  (daily/transform/cloud-bootstrap builds add `--exclude tag:backtest`)
- Test: `tests/test_backtest_store.py`, extend `tests/test_transform.py`

**Interfaces:**
- Produces:
  - `write_results(con, result: BacktestResult, qualified: pd.DataFrame,
    baseline: pd.DataFrame, *, git_commit: str, data_end: date) -> str`
    returning the new `run_id`; creates schema/tables if missing; replaces
    all rows of `backtest.runs, trades, fold_params, skips,
    chance_baseline` in one transaction (BEGIN … COMMIT, ROLLBACK on error).
  - `fct_backtest_trade`: one row per out-of-sample trade + `board`,
    `board_history_unknown`.
  - `fct_strategy_performance`: one row per strategy × ticker with: trades,
    win_rate, mean_net, median_net, total_compounded, max_drawdown (of the
    trade-by-trade equity curve), exposure_pct (days in position / trading
    days in the out-of-sample window), skip counts, buy_and_hold_return and
    ihsg_return over the same window (from `fct_daily_price`),
    pair_qualified, strategy_qualified, board_history_unknown.
  - dbt tests: unique `(strategy, ticker)`; not_null keys; `win_rate between
    0 and 1`; accepted_values on `exit_reason`.

- [ ] **Step 1: Failing tests:** `test_write_creates_tables_and_replaces`
  (write twice → second run's rows only), `test_write_rolls_back_on_error`
  (inject a bad frame → previous rows intact), `test_daily_build_excludes_backtest`
  (assert the dbt args), and an end-to-end dbt test on the existing made-up
  dataset: write a tiny hand-made backtest result, run `dbt build --select
  tag:backtest`, assert one known `fct_strategy_performance` row.
- [ ] **Step 2: FAIL. Step 3: implement. Step 4: PASS + ruff (+ the
  existing dbt test suite still passes). Step 5: Commit** `feat: backtest
  results tables and performance marts`.

### Task 7: CLI, report and monthly workflow

**Files:**
- Create: `src/idx_signal/backtest/report.py`,
  `.github/workflows/monthly-backtest.yml`
- Modify: `src/idx_signal/cli.py` (commands `backtest`, `backtest-report`),
  `.gitignore` (confirm `data/` covers `data/reports/`)
- Test: `tests/test_backtest_report.py`, `tests/test_cli.py`,
  `tests/test_workflows.py`

**Interfaces:**
- Produces:
  - `idx backtest --target dev|prod`: connect (dev
    `warehouse.connect()`, prod `cloud.connect()` with phase 3 error
    handling), load, `run_walkforward`, `qualify`, `chance_baseline`,
    `write_results`, then `run_dbt(["build", "--select", "tag:backtest"],
    target)`. Prints a one-line summary (strategies, stocks, OOS trades,
    qualifying pairs, chance pairs, minutes taken). Writes the same counts to
    `$GITHUB_STEP_SUMMARY` when set.
  - `idx backtest-report --target dev|prod` → `data/reports/backtest-YYYY-MM.md`:
    per strategy: OOS pooled trades, win rate, mean net, vs buy-and-hold and
    IHSG; qualifying pairs vs chance average; parameters chosen per fold
    (stability); sets tried; skip counts; coverage and survivorship warning
    (parent spec wording); `board_history_unknown` and `forced_exit` counts;
    the top 10 qualifying pairs; the fixed disclaimer "Strategy output based
    on past data, not investment advice." Reads only from the warehouse.
  - Workflow: `on: schedule: cron "0 13 1 * *"` (20:00 WIB on the 1st) +
    `workflow_dispatch`; same steps as `daily.yml` (checkout@v7,
    setup-uv@v10.4.2, `uv sync --locked`), runs `uv run idx backtest
    --target prod`; `MOTHERDUCK_TOKEN` on the run step only; `permissions:
    contents: read`; `concurrency: group: motherduck-writes` shared with
    `daily.yml` (change daily's group to the same name) so the two never
    write at once; `timeout-minutes: 45`; `if: failure()` summary line like
    daily.
- [ ] **Step 1: Failing tests:** CLI happy path with a monkeypatched engine
  (dev), prod missing-token path, report rendering on a tiny warehouse
  (disclaimer present, no per-stock lines beyond top 10), workflow YAML
  assertions (cron, secret only on run step, shared concurrency group, pins).
- [ ] **Step 2: FAIL. Step 3: implement. Step 4: PASS + ruff. Step 5: Real
  dev run:** `uv run idx backtest --target dev` on the full local warehouse;
  record wall time and summary in the report file. If over 20 minutes,
  optimise (Task 5 note) before committing. **Step 6: Commit**
  `feat: backtest CLI, report and monthly workflow`.

### Task 8: Study guide and README

**Files:**
- Create: `docs/study/phase-4.md`
- Modify: `README.md` (phase 4 section, commands, monthly workflow note)

- [ ] **Step 1:** Write `phase-4.md` per the parent spec's Study guides
  section: what was built; key-file walkthrough (rules, engine, strategies,
  walk-forward, baseline, store, marts); why in-house, why walk-forward,
  why pooled tuning, why the chance baseline, why `live` parameters are
  honest; IDX rules with sources; the grids; known limits (board history,
  forced exits, survivorship, 2023's short tuning window); real numbers from
  Task 7's dev run (wall time, OOS trades, qualifying pairs vs chance); 8–10
  interview questions with short answers.
- [ ] **Step 2:** README section. **Step 3: Commit** `docs: phase 4 study
  guide and README`.

### Task 9: Bring-up with the owner (controller, not dispatched)

- [ ] Push the branch (owner OK), open a PR, CI green.
- [ ] After merge: `gh workflow run monthly-backtest.yml`, watch it, check
  `fct_strategy_performance` in MotherDuck, run `idx backtest-report
  --target prod`, show the owner the report (the phase 4 demo).
