# Portfolio Simulation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replay the saved backtest trades day by day with one limited balance, for the digest and each rule, and show the result on a dashboard page.

**Architecture:** A new package `src/idx_signal/portfolio/` with four small modules: the day-by-day simulator (pure), the choosing rules (monthly list, scores), the runner (all portfolios, periods, settings, random runs) and the store. A new command `idx portfolio` reads `backtest.trades` and the price marts and writes two tables; the report and the dashboard only read those.

**Tech Stack:** Python 3, numpy, pandas, DuckDB/MotherDuck, Typer, Streamlit, Plotly, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-23-portfolio-simulation-design.md`

## Global Constraints

- Main setting: start Rp100,000,000; at most 10 positions; at most 2 new buys a day. Other settings: positions 5, 10, 20 x new buys 1, 2, 5 (nine in all), at Rp100,000,000 only.
- Starting amounts to choose from: Rp10, 25, 50, 100 and 250 million, each simulated with the main limits (10, 2).
- Random runs: 1,000 for the main limits at every amount, 100 for each other combination of limits.
- "The record helps" needs a final balance above **99%** of the random runs. "Too little history" when fewer than half of the buys had at least 5 earlier trades.
- Score = (sum of the stock's results + 5 x the rule's average) / (number of trades + 5), from trades with `exit_date` before the signal day, `open_at_end` left out.
- No number may use information from after its day.
- The digest, its list, the rule gate and the silent trial do not change. Nothing here can call Telegram.
- Public output (logs, job summary, PR text, committed docs) has no real tickers. Test tickers are made up (`AAAA`, `BBBB`).
- `dashboard/` must not import `idx_signal`.
- Percentages are fractions in tables (0.12 = 12%). A fall is zero or negative.
- Run tests with `.venv/bin/python -m pytest -q <path>`; before each commit also `.venv/bin/ruff check . && .venv/bin/ruff format .`
- Commit by path, on branch `design/portfolio-simulation`, with `git -c user.email=148993296+iqalllz@users.noreply.github.com commit`, ending in `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`. Do not push.

## Review Focus

Each line is pinned by a test in the task named.

1. A held stock is suspended for days (no price rows): it keeps its last known price and the balance has no gap or NaN. (Task 1)
2. The balance shrinks until no lot is affordable: the run goes on to the last day without buying, never below zero cash. (Task 1)
3. A rule has no trades in a period, or the digest never gets a list: a flat balance and "too little history", or no digest rows, not a crash. (Task 3)
4. A new backtest is saved while the simulation is running: nothing is written, with a clear message. (Task 4)
5. The page opens when the tables are missing or belong to another run: a sentence, no numbers. (Task 6)

---

### Task 1: The day-by-day simulator

**Files:**
- Create: `src/idx_signal/portfolio/__init__.py` (one-line docstring), `src/idx_signal/portfolio/simulate.py`
- Test: `tests/test_portfolio_simulate.py`

**Interfaces:**
- Consumes: `config.BACKTEST_MAX_ADV_SHARE` (0.05), `config.LOT_SIZE` (100), frames of `backtest.data.load_prices` (columns `date`, `adj_open`, `adj_close`, `adv20`), `Rules.buy_fee(day) -> float`.
- Produces:
  - `Limits(start: float = 100_000_000, max_positions: int = 10, max_new_per_day: int = 2)`, frozen dataclass; `MAIN = Limits()`.
  - `prepare(trades: DataFrame, prices: dict[str, DataFrame], days: list[date], rules) -> Book`. `trades` has the `backtest.trades` columns. Row i of the frame is trade i in the book.
  - `simulate(book: Book, priority: np.ndarray, limits: Limits = MAIN) -> Run`. `priority[i]`: lower is bought first.
  - `Run(balance: np.ndarray, taken: np.ndarray, invested_share: float)`: closing balance per day, positions of the trades bought (in buying order), mean of 1 - cash / balance.
  - `worst_fall(balance: np.ndarray, start: float) -> float`: deepest fall from a peak, the start counting as the first peak; 0.0 if it never falls.

- [ ] **Step 1: Write the failing tests**

Helpers in the test file: `FEES` with `buy_fee` returning 0.002; `frame(closes, opens=None, adv=1e12)` on consecutive days from 2026-01-05 (`DAYS`); `trade(ticker, signal, entry, exit, price, net, reason="signal")` taking day numbers. Limits in the tests: `Limits(1_000_000, 2, 1)` unless said.

```python
def test_one_trade_by_hand():
    # Half of Rp1m buys 5 lots at 1,000 = 500,000. Bought on day 1, sold on day 3.
    prices = {"AAAA": frame(closes=[1000, 1010, 1020, 1100, 1100], opens=[1000] * 5)}
    book = prepare(trades(trade("AAAA", 0, 1, 3, 1000, 0.10)), prices, DAYS[:5], FEES)
    run = simulate(book, np.zeros(1), Limits(1_000_000, 2, 1))
    assert run.balance == pytest.approx(
        [
            1_000_000,
            500_000 + 500_000 * 0.998 * 1.01,
            500_000 + 500_000 * 0.998 * 1.02,
            1_050_000,
            1_050_000,
        ]
    )
    assert list(run.taken) == [0]
```

Further tests, one behaviour each, with these assertions:

| Test | Setup | Assert |
|---|---|---|
| `test_split_or_dividend_during_a_hold_is_not_a_loss` | adjusted prices flat at 500, traded entry price 1,000 | balance on the hold days == 1,000,000 - 500,000 x 0.002 |
| `test_lot_too_expensive_takes_the_next_stock` | first by priority costs 6,000 a share (one lot 600,000 > stake 500,000), second 1,000 | `taken == [1]` |
| `test_five_percent_limit_shrinks_the_buy` | `adv20` = 4,000,000 on the signal day | 2 lots bought: day-1 cash is 800,000 |
| `test_unknown_adv_is_not_bought` | `adv20` NaN on the signal day | `taken` empty |
| `test_new_buys_per_day_limit` | 2 signals on one day, limit 1 | only the lower priority one |
| `test_position_limit` | 3 entries on 3 days, all held, limit 2 | third not taken |
| `test_sale_money_and_place_are_free_the_next_day` | 1 position max; A sold on day 3; B can enter on day 3, C on day 4 | `taken` is A then C |
| `test_stock_already_held_is_skipped` | same ticker twice, second entry during the first hold | second not taken |
| `test_bought_and_sold_on_the_same_day` | entry day == exit day, net -0.05 | balance that day == 975,000 |
| `test_open_trade_is_valued_not_sold` | `exit_reason="open_at_end"`, exit on the last day, net 0.5 | last balance uses 0.998 x adjusted close / open, not 1.5 |
| `test_suspended_stock_keeps_its_last_price` | no price rows for two days of the hold | those balances equal the day before; no NaN |
| `test_running_out_of_money` | one position, 40 trades of -0.90 in a row | length of balance == days; every balance >= 0; later trades not taken |
| `test_one_position_compounds` | `Limits(1e12, 1, 1)`, price 1, `adv=1e15`, nets 0.1, -0.2, 0.3 back to back | final / 1e12 == approx(1.1 x 0.8 x 1.3, rel=1e-6) |
| `test_worst_fall` | `[90, 120, 60, 130]`, start 100 | == -0.5; `[110, 120]` gives 0.0; `[90]` gives -0.1 |

- [ ] **Step 2: Run them.** `.venv/bin/python -m pytest -q tests/test_portfolio_simulate.py`. Expected: FAIL, `No module named 'idx_signal.portfolio'`.

- [ ] **Step 3: Implement `prepare` and `worst_fall`**

Each trade gets a `path`: what Rp1 paid is worth at each close from the entry day. During the hold it is (1 - buy fee on the entry day) x adjusted close / adjusted open of the entry day; on the exit day it is 1 + `net_return`. An `open_at_end` trade has no exit: its path runs to the last day and its exit is `len(days)`. Adjusted closes are aligned to `days` and filled forward. `max_spend` = 0.05 x `adv20` on the signal day, 0 when unknown.

- [ ] **Step 4: Implement `simulate`** with this loop. Speed matters (87,000 runs): do not value positions one by one each day.

```python
worth = np.zeros(n)  # all holdings at each close, incl. money from that day's sales
freed = np.zeros(n + 1)  # sale money that becomes cash on this day
for d in range(n):
    cash += freed[d]
    held = {t: x for t, x in held.items() if x >= d}  # a place is free the day after
    stake = previous_balance / limits.max_positions
    bought = 0
    for i in candidates_of_day_by_priority[d]:
        if bought == limits.max_new_per_day or len(held) == limits.max_positions:
            break
        if ticker[i] in held:
            continue
        lots = int(min(stake, cash, max_spend[i]) // lot_cost[i])
        if lots == 0:
            continue
        paid = lots * lot_cost[i]
        cash -= paid
        worth[d : d + len(path[i])] += paid * path[i]
        if exit_[i] < n:
            freed[exit_[i] + 1] += paid * (1 + net[i])
        held[ticker[i]] = exit_[i]
        taken.append(i)
        bought += 1
    balance[d] = previous_balance = cash + worth[d]
```

- [ ] **Step 5: Run the tests.** Expected: PASS.
- [ ] **Step 6: Commit** `Portfolio: simulate one balance day by day`.

---

### Task 2: Which trades, and which first

**Files:**
- Create: `src/idx_signal/portfolio/choose.py`
- Test: `tests/test_portfolio_choose.py`

**Interfaces:**
- Consumes: `walkforward.qualify(trades) -> DataFrame[strategy, ticker, trades, mean_net, pair_qualified, strategy_qualified]`, `STRATEGIES[name].on_trial`.
- Produces:
  - `list_on(trades: DataFrame, day: date) -> set[tuple[str, str]]`: (strategy, ticker) pairs the digest would have had on `day`.
  - `digest_trades(trades: DataFrame) -> tuple[DataFrame, date | None]`: trades whose pair is on the list of the 1st of the signal's month, and the first month with a non-empty list (None if never).
  - `scores(candidates: DataFrame, history: DataFrame) -> DataFrame` with columns `score`, `earlier` (closed trades of that pair before the signal day), same index as `candidates`.
  - `by_record(score: Series, seed: list[int]) -> np.ndarray` and `at_random(n: int, seed: list[int]) -> np.ndarray`: priorities for `simulate`. Ties in `by_record` are broken by `np.random.default_rng(seed)`.

- [ ] **Step 1: Write the failing tests**

| Test | Assert |
|---|---|
| `test_list_uses_only_trades_closed_before_the_day` | 15 winning trades, the 15th closing on 1 March: `list_on(1 March)` is empty, `list_on(2 March)` has the pair |
| `test_list_leaves_out_trial_rules_and_losing_rules` | a `rsi_weak_market` pair with 20 winners is out; a winning pair of a rule that loses overall is out |
| `test_list_matches_qualify` | on a mixed frame, `list_on(day after the last exit)` == pairs of `qualify` with both flags true, minus trial rules |
| `test_digest_trades_follow_the_month_of_the_signal` | a signal on 28 Feb bought on 2 March uses February's list |
| `test_digest_without_any_list` | returns an empty frame and None |
| `test_score_by_hand` | rule average before the day 0.02; stock has 1 trade of 0.50: score == (0.50 + 5 x 0.02) / 6, `earlier` == 1 |
| `test_one_lucky_trade_does_not_beat_twenty_good_ones` | rule average 0.0; 1 trade of +0.30 scores below 20 trades of +0.08 |
| `test_score_without_history` | first ever signal: score 0.0, `earlier` 0; a new stock later gets the rule's average |
| `test_open_and_same_day_trades_are_not_history` | an `open_at_end` trade and one with `exit_date` == signal day change nothing |
| `test_two_rules_keep_separate_records` | the same ticker under two rules gets two different scores |
| `test_ties_are_random_but_repeatable` | equal scores: same seed gives the same order, another seed another one |

- [ ] **Step 2: Run them.** Expected: FAIL, module not found.
- [ ] **Step 3: Implement.** `scores` must handle 12,000 trades in under 2 seconds: per rule and per pair, sort by `exit_date`, take cumulative sums, and use `searchsorted(signal_day, side="left")`.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `Portfolio: the monthly list and the record score, without hindsight`.

---

### Task 3: Every portfolio, period and setting

**Files:**
- Create: `src/idx_signal/portfolio/run.py`
- Test: `tests/test_portfolio_run.py`

**Interfaces:**
- Consumes: Tasks 1 and 2; `load_ihsg` frame (`date`, `adj_close`).
- Produces: `run_portfolios(trades, prices, ihsg, rules, *, repeats: int = 1000, other_repeats: int = 100, strategies: list[str] | None = None) -> tuple[DataFrame, DataFrame]` (results, daily). `strategies` defaults to all of `STRATEGIES`.
  - `RESULTS` columns: `portfolio, period, start_date, end_date, max_positions, max_new_per_day, is_main, start_balance, final_best, worst_fall_best, final_random_p5, final_random_p50, final_random_p95, worst_fall_random_p5, worst_fall_random_p50, worst_fall_random_p95, random_runs, beaten_share, trades_taken, win_rate, skipped_share, invested_share, known_share, verdict, final_ihsg, worst_fall_ihsg`
  - `DAILY` columns (main limits, every amount): `portfolio, period, start_balance, date, best, random_p5, random_p50, random_p95, ihsg`
  - `AMOUNTS = (10_000_000, 25_000_000, 50_000_000, 100_000_000, 250_000_000)`. `is_main` is true for limits (10, 2) at Rp100 million.
  - `portfolio` is `"digest"` or the strategy's code name. `period` is `"since_2023"` or `"since_digest"`. `verdict` is `"helps"`, `"no better than random"` or `"too little history"`.

Decisions the signature does not show:
- Days are the IHSG dates from the period's start to its last date. `since_2023` starts on 2023-01-01; `since_digest` on the first list month and exists only if there is one. The digest is only in `since_digest`.
- A period takes trades with `entry_signal_date` on or after its start. Scores use all earlier trades of the rule, also from before the start.
- IHSG: the starting money bought at the last close before the start (the first close if there is none).
- `beaten_share`: share of random runs with a strictly lower final balance. `skipped_share`: 1 - taken / possible buys. `known_share`: share of buys with `earlier` >= 5. `win_rate`: closed buys only, NaN without any.
- Seeds: `[zlib.crc32(f"{portfolio}|{period}|{max_positions}|{max_new_per_day}".encode()), run]`; run 0 breaks ties for best record, runs 1.. are the random ones. The amount is not part of the seed: the five amounts share their random orders.
- Candidates are sorted by `entry_signal_date, strategy, ticker` before any random draw.

- [ ] **Step 1: Write the failing tests** (small frames, `repeats=50, other_repeats=5`)

| Test | Assert |
|---|---|
| `test_periods_and_settings` | 2 rules and a digest list: 2 x 13 rows since 2023, 3 x 13 since the digest (nine limits at Rp100m, four more amounts); one `is_main` row per portfolio and period |
| `test_small_account_cannot_buy_an_expensive_stock` | one stock at 16,500 a share: `trades_taken` is 0 at Rp10m and 1 at Rp100m |
| `test_amount_changes_only_the_money` | cheap stocks (price 1, `adv=1e15`): `final_best / start_balance` and `beaten_share` are equal for all five amounts (rel=1e-3) |
| `test_no_hindsight` | pick a day t. Set `net_return` of every trade closing after t to -0.5, drop trades signalled after t, and change every price after t: `DAILY` up to and including t is identical, for best, all percentiles and IHSG |
| `test_adding_a_rule_changes_no_other_portfolio` | rows of rule A with `strategies=["A"]` equal those with `["A", "B"]` |
| `test_same_input_same_result` | two calls give equal frames |
| `test_equal_records_land_inside_the_random_range` | no history at all: `final_random_p5 <= final_best <= final_random_p95`, `verdict == "too little history"` |
| `test_verdict_helps` | stocks with known good records keep winning, the others keep losing: `beaten_share > 0.99`, `"helps"` |
| `test_verdict_needs_99_percent` | unit test of the verdict function: 0.99 and known 1.0 gives `"no better than random"`; 0.991 gives `"helps"`; known 0.49 gives `"too little history"` |
| `test_rule_without_trades` | final == start, fall 0.0, `trades_taken` 0, `win_rate` NaN, `"too little history"` |
| `test_no_digest_list_ever` | no `since_digest` rows; `since_2023` complete |
| `test_ihsg_by_hand` | closes 100 (before the start), 110, 88: final 88,000,000, worst fall -0.2 |

- [ ] **Step 2: Run them.** Expected: FAIL, module not found.
- [ ] **Step 3: Implement.** Prepare each book once per portfolio and period and reuse it for all amounts, settings and runs.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `Portfolio: run every portfolio against random picks`.

---

### Task 4: Tables and the command

**Files:**
- Create: `src/idx_signal/portfolio/store.py`
- Modify: `src/idx_signal/backtest/store.py` (extract the transaction), `src/idx_signal/cli.py` (new command after `backtest`)
- Test: `tests/test_portfolio_store.py`, `tests/test_cli.py`

**Interfaces:**
- Produces:
  - in `backtest/store.py`: `replace_tables(con, tables: dict[str, dict[str, str]], frames: dict[str, DataFrame], run_id: str, before_commit=None) -> None`, the existing BEGIN / create / insert / COMMIT / ROLLBACK block, now called by `write_results`. No change in behaviour.
  - `portfolio/store.py`: `load_trades(con) -> tuple[str, DataFrame]` (latest `run_id`, trades of that run, date columns as `datetime.date`), `write_portfolios(con, results, daily, run_id) -> None` for `backtest.portfolio_results` and `backtest.portfolio_daily`, and `class RunChanged(RuntimeError)`.
  - command `idx portfolio --target dev|prod`.

- [ ] **Step 1: Write the failing tests**
  - Store: `test_write_and_replace` (second write leaves only the second run's rows, with its `run_id`); `test_missing_numbers_become_null` (`win_rate` NaN is NULL); `test_refuses_when_the_backtest_changed` (`backtest.runs` holds another run id: `RunChanged`, and the old portfolio rows are still there); `test_failure_keeps_the_old_tables`; `test_only_its_two_tables_change` (every other table in `backtest` and `signals` has the same rows before and after); `test_portfolio_cannot_send` (no module in `idx_signal.portfolio` imports `idx_signal.signals`).
  - CLI: `test_portfolio_prints_counts_only` (output matches `Portfolio simulation done: 15 portfolios, 5 amounts, 9 settings, \d+\.\d min\.` with `run_portfolios` faked, the same line in `$GITHUB_STEP_SUMMARY`, and no ticker); `test_portfolio_without_a_backtest` (exit 1, `No backtest results found: run \`idx backtest\` first.`); `test_portfolio_bad_target_is_rejected`; `test_portfolio_error_hides_details` (an exception with a secret-looking text: exit 1, only the class name shown); `test_portfolio_run_changed` (exit 1, `A new backtest was saved meanwhile: run \`idx portfolio\` again.`).
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** The run check happens inside the transaction, as `before_commit`. The command closes its connection while it simulates and opens a new one to write, like `backtest`. Errors follow the pattern of the `trial` command; the line goes through `_public_line`. "15 portfolios" counts the main rows.
- [ ] **Step 4: Run** `tests/test_portfolio_store.py tests/test_cli.py tests/test_backtest_store.py`. Expected: PASS.
- [ ] **Step 5: Commit** `Portfolio: store the results, new command idx portfolio`.

---

### Task 5: First real run, report and monthly job

**Files:**
- Modify: `src/idx_signal/backtest/report.py` (`_portfolio_section`, after `_gate_section`), `.github/workflows/monthly-backtest.yml`
- Test: `tests/test_backtest_report.py`, `tests/test_workflows.py`

**Interfaces:**
- Consumes: the two tables of Task 4.

- [ ] **Step 1: Run it for real on the local warehouse.** `.venv/bin/idx portfolio --target dev`. Expected: `15 portfolios, 5 amounts, 9 settings`, under 10 minutes on the laptop. If slower, profile and fix before going on.
- [ ] **Step 2: Check it against an independent count.** In a scratch script (not committed): the digest's candidate trades since the first list month with a monthly list built in plain SQL must give the same count, win rate and mean as `digest_trades`. The design's quick check, on data to 2026-12-04, had 880 closed trades counted by entry month; expect a small difference because the plan uses the signal's month. Any other difference is a bug in one of the two.
- [ ] **Step 3: Write the failing tests**
  - `test_report_shows_the_portfolios`: heading `## With limited money`, a row per portfolio and period of the main setting, a second table with the five amounts and a third with the nine settings.
  - `test_report_without_portfolios_still_works`: `Not simulated for this backtest yet: run \`idx portfolio\`.`, also when the tables hold another `run_id`.
  - `test_monthly_portfolio_runs_after_the_backtest`: step `Run portfolio simulation` directly after `Run monthly backtest`, `run` is `uv run idx portfolio --target prod`, `env` only `MOTHERDUCK_TOKEN`; and change `test_monthly_backtest_token_only_on_run_step_and_pins` to allow the token on exactly these two steps.
- [ ] **Step 4: Run them.** Expected: FAIL.
- [ ] **Step 5: Implement.** Failure text of the job: `Monthly backtest failed - see the log of the step that failed. If that is 'Run portfolio simulation', the backtest and the live list are already saved. GitHub emails the owner on scheduled-run failures.` Update the workflow's header comment.
- [ ] **Step 6: Run the tests.** Expected: PASS.
- [ ] **Step 7: Commit** `Portfolio: report section and monthly step`.

---

### Task 6: The dashboard page

**Files:**
- Create: `dashboard/pages/portfolio.py`
- Modify: `dashboard/app.py` (page and menu entry, last), `dashboard/queries.py`, `dashboard/charts.py`, `dashboard/rules.py` (new constant `DIGEST_NAME = "The digest"`; not in `NAMES`, which a test compares with the strategies), `tests/dashboard/conftest.py`
- Test: `tests/dashboard/test_queries.py`, `test_charts.py`, `test_pages.py` (`PAGES`, menu labels `["Today", "Stock", "Live", "Strategies", "Portfolio"]`)

**Interfaces:**
- Produces: `queries.portfolio_results(cur) -> DataFrame` and `queries.portfolio_daily(cur, portfolio: str, period: str, start: int) -> DataFrame` (columns of Task 3; empty when the table is missing or its `run_id` is not `MARTS_RUN`); `charts.balance_chart(daily: DataFrame) -> go.Figure` (band p5-p95 in grey, solid line best record, dashed line IHSG, y in millions of rupiah, `CHART_CONFIG` as elsewhere).

Copy fixed by the spec or here:
- Title `What if you had followed this?`; caption `At most 10 stocks, 2 new buys a day, after fees.` Choice `Starting money`: `Rp10m`, `Rp25m`, `Rp50m`, `Rp100m` (default), `Rp250m`. The other-limits expander says `With Rp100 million`.
- No data: `The simulation has not been run for the latest backtest yet.`
- Three lines, each starting `**Yes.**` or `**No.**`: `It made money`; `It did better than IHSG`; `Picking by record beat random picks (better than 412 of 1,000)`. With `verdict == "too little history"` the third is `**Too little history to tell** whether picking by record helps.` The third is "Yes" only for `"helps"`.
- Trial rules (`on_trial` in `rule_gate`): `Chosen after seeing these years, so this looks better than it is. The silent trial is the fair test.`
- Expander `What this leaves out`: the six points of the spec's section of that name, one short sentence each.

- [ ] **Step 1: Write the failing tests**
  - Queries: rows of the right run only; empty for a missing table and for another run.
  - Chart: three visible series, dashed IHSG, values divided by 1,000,000.
  - Page: opens on the digest and `since_digest`, with no choice of period for the digest; another rule offers both periods; each of the three lines in both answers; "too little history"; the trial line on `rsi_weak_market` and not on `donchian`; table of all portfolios for the chosen period; other limits in an expander; the "not been run" sentence without any `Rp` amount when the tables are missing or old; picking `Rp10m` changes every amount on the page, including IHSG and the table of all portfolios; the query parameters `portfolio`, `period` and `money` keep the choice, and an unknown value falls back to the default.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement**, reusing `common`, `drawings` colours and the page layout of `strategies.py`.
- [ ] **Step 4: Run** `tests/dashboard`. Expected: PASS.
- [ ] **Step 5: Look at it** in the browser against the local warehouse (`IDX_DASHBOARD_DB=data/warehouse.duckdb`), at 375 px and desktop width, light and dark: the five menu entries fit on one phone line, no sideways scrolling, chart readable, no console errors.
- [ ] **Step 6: Commit** `Dashboard: a page for the portfolio simulation`.

---

### Task 7: Study notes and README

**Files:**
- Create: `docs/study/phase-6.md`
- Modify: `README.md` (phase list, commands, monthly job), `docs/superpowers/specs/2026-12-23-portfolio-simulation-design.md` only if something was built differently

- [ ] **Step 1: Write `phase-6.md`** in the style of `phase-5c.md`: the question, a worked example with four days by hand, why the digest's list needed rebuilding month by month, why the score is pulled towards the average, how to read "better than x of 1,000", the real results of Task 5 (percentages only, IHSG next to each), interview questions, known limits. State the results as they are, also if every portfolio lost.
- [ ] **Step 2: Update the README.**
- [ ] **Step 3: Run everything:** the full test suite, `ruff check .`, `ruff format --check .`. Expected: all pass. Scan the branch diff for tickers, tokens and `/Users/` paths.
- [ ] **Step 4: Commit** `Docs: phase 6, the portfolio simulation`.
