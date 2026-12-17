# Rule Gate and Silent Trial Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Judge whole rules instead of single stocks, add two filtered rules, and track passing rules live without sending them.

**Architecture:** Two new strategy classes subclass existing ones and are flagged `on_trial`, which keeps them out of the live snapshot. A new `backtest/gate.py` turns out-of-sample trades and the random repeats into one pass/fail row per rule. Rules that pass get a trial snapshot, which the existing `replay()` follows each evening in separate `signals.trial_*` tables.

**Tech Stack:** Python, pandas, DuckDB/MotherDuck, dbt, Typer, GitHub Actions, Streamlit. No new package.

**Spec:** `docs/superpowers/specs/2026-12-16-rule-gate-and-trial-design.md`

## Global Constraints

- The digest, live pairs, live tables and open positions do not change.
- Trial rules never reach Telegram and never show as "may signal".
- IHSG filter: close **below its 200-day average**. Calm filter: skip when the adjusted close rose **more than 10%**; exactly 10% is allowed. Both are constants, not grid parameters.
- Gate: at least **3 of the last 4** test years positive (mean and day mean both above zero, year has at least **30** closed trades); both above zero overall; both above the **highest** of the **20** random repeats.
- "Day mean": average the trades of each entry signal day, then average the days. Closed trades only (`open_at_end` excluded).
- Trial tables: `signals.trial_snapshots`, `trial_snapshot_runs`, `trial_decisions`, `trial_days`, `trial_positions`. Mart: `marts.fct_trial_signal`. Gate table: `backtest.rule_gate`.
- Public output (Actions logs, summaries, command output on prod) shows counts only, never tickers.
- `dashboard/` never imports `idx_signal` and contains no write SQL.
- Never print or log a token. Work on branch `backtest-signal-gate`. Do not push.
- Commits: author email `148993296+iqalllz@users.noreply.github.com` via one-off `-c user.email=...`, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Before each commit: `uv run ruff format`, `uv run ruff check`, `uv run pytest -q`.

## Review Focus

1. **A stock up exactly 10%** (1,000 to 1,100 gives 0.10000000000000009 in floats): still a signal. Task 1.
2. **The newest IHSG close is NULL**: the flag uses the last known close instead of silently turning off. Task 1.
3. **No rule passes the gate in a later month**: the trial opens nothing new, open positions still finish, and the command succeeds. Task 4.
4. **The dashboard is deployed before the first new backtest**: the gate and trial tables do not exist yet; every page still works. Task 6.
5. **A trial rule whose stock has a good record**: the Stock page must say it is not sent, not "Not qualified: qualified". Task 6.

---

### Task 1: Market flag, two rules, and a closed door to live

**Files:**
- Modify: `src/idx_signal/backtest/data.py`, `src/idx_signal/backtest/strategies/base.py`, `.../strategies/__init__.py`, `src/idx_signal/signals/snapshot.py`, `dashboard/rules.py`
- Create: `src/idx_signal/backtest/strategies/rsi_weak_market.py`, `.../strategies/volume_spike_calm.py`
- Test: `tests/test_backtest_data.py`, `tests/test_backtest_strategies.py`, `tests/test_signals_snapshot.py`, `tests/test_backtest_walkforward.py`, `tests/dashboard/test_rules.py`

**Interfaces:**
- Produces: `data.market_weak(ihsg: pd.DataFrame) -> pd.Series` (bool, indexed by date); every frame from `load_prices` has a bool column `market_weak`; `data.MARKET_WINDOW = 200`
- Produces: `Strategy.on_trial: ClassVar[bool] = False`; classes `RSIWeakMarket` (`"rsi_weak_market"`) and `VolumeSpikeCalm` (`"volume_spike_calm"`, `MAX_RISE = 0.10`), both `on_trial = True`, both in `STRATEGIES`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_backtest_data.py   (ihsg(closes) builds a date/adj_close frame)
def test_market_weak_is_false_until_200_closes_exist():
    weak = market_weak(ihsg(np.linspace(8000, 6000, 201)))
    assert not weak.iloc[:199].any() and weak.iloc[199:].all()


def test_market_weak_takes_the_last_known_close_when_the_newest_is_missing():
    weak = market_weak(ihsg([*np.linspace(8000, 6000, 200), np.nan]))
    assert weak.iloc[-1]


def test_market_weak_never_looks_ahead():
    closes = 7000 + np.cumsum(np.random.default_rng(0).normal(0, 60, 300))
    full = market_weak(ihsg(closes))
    for k in range(195, 300):
        assert market_weak(ihsg(closes[: k + 1])).equals(full.iloc[: k + 1])


def test_load_prices_adds_market_weak_to_every_stock(con):
    assert all(f["market_weak"].dtype == bool for f in load_prices(con).values())


# tests/test_backtest_strategies.py   (make_prices gains market_weak=True)
def test_rsi_weak_market_keeps_only_weak_days():
    prices = random_walk_prices()
    prices["market_weak"] = np.arange(len(prices)) % 2 == 0
    for params in RSIReversion.grid:
        e0, x0 = RSIReversion(**params).signals(prices)
        e1, x1 = RSIWeakMarket(**params).signals(prices)
        assert np.array_equal(e1, e0 & prices["market_weak"].to_numpy())
        assert np.array_equal(x1, x0)


def test_rsi_weak_market_without_the_flag_is_an_error():
    with pytest.raises(KeyError):
        RSIWeakMarket(**RSIWeakMarket.grid[0]).signals(
            random_walk_prices().drop(columns="market_weak")
        )


@pytest.mark.parametrize("close, fires", [(1100, True), (1101, False), (1010, True)])
def test_volume_spike_calm_skips_days_up_more_than_ten_percent(close, fires):
    closes = np.r_[np.full(30, 1000.0), close]
    volume = np.r_[np.full(30, 1000.0), 9000.0]
    entries, _ = VolumeSpikeCalm(x=2, h=20).signals(make_prices(closes, volume=volume))
    assert entries[-1] == fires


def test_new_rules_share_their_parents_grid_and_exit():
    for new, old in ((RSIWeakMarket, RSIReversion), (VolumeSpikeCalm, VolumeSpike)):
        assert new.grid == old.grid and new.on_trial and not old.on_trial
        for p in new.grid:
            assert new(**p).time_stop() == old(**p).time_stop()
            assert new(**p).describe_exit() == old(**p).describe_exit()


# tests/test_signals_snapshot.py
def test_rules_on_trial_never_enter_the_live_snapshot():
    # 15 winning trades each for volume_spike and volume_spike_calm on AAAA
    with_trial = build_snapshot(both, params, companies(AAAA={}), DATA_END)
    without = build_snapshot(old_only, params, companies(AAAA={}), DATA_END)
    pd.testing.assert_frame_equal(with_trial, without)
    assert set(with_trial["strategy"]) == {"volume_spike"}


# tests/test_backtest_walkforward.py
def test_new_rules_do_not_change_the_old_rules_trades():
    old = {k: v for k, v in STRATEGIES.items() if not v.on_trial}
    a = run_walkforward(prices, companies, rules, old, data_end=END).trades
    b = run_walkforward(prices, companies, rules, STRATEGIES, data_end=END).trades
    pd.testing.assert_frame_equal(a, b[b["strategy"].isin(old)].reset_index(drop=True))
```

Update `test_backtest_strategies.py:33` (the registry's expected names) to the seven names.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest tests/test_backtest_data.py tests/test_backtest_strategies.py tests/test_signals_snapshot.py tests/test_backtest_walkforward.py tests/dashboard/test_rules.py -q`
Expected: import errors for the new names.

- [ ] **Step 3: Implement**

- `market_weak`: forward-fill closes, `rolling(200, min_periods=200)`, strictly below; an unknown average is False. `load_prices` calls `load_ihsg(con)` itself and maps by date; a stock date the index lacks is False.
- `RSIWeakMarket.signals`: parent's entries `&` `prices["market_weak"]`.
- `VolumeSpikeCalm.signals`: compare `round(rise, 9) <= MAX_RISE` (Review Focus 1). A missing previous close already gives no parent entry.
- `build_snapshot`: drop pairs whose `STRATEGIES[name].on_trial` is true.
- `dashboard/rules.py`: names "Oversold bounce, weak market" and "Volume spike, calm day"; `WHAT` sentences "Buys after a sharp fall, but only while the whole market is weak." and "Buys after heavy trading that closes up, unless the price already jumped more than 10%."; `max_days`, `exit_rule` and `why` treat each like its parent, with `why` adding " IHSG was below its 200-day average." and " The price rose no more than 10% that day."

- [ ] **Step 4: Run the full suite.** Run: `uv run pytest -q`. Expected: all pass.

- [ ] **Step 5: Commit.** `feat: two filtered rules, kept out of live signals`

---

### Task 2: The rule gate

**Files:**
- Create: `src/idx_signal/backtest/gate.py`, `tests/test_backtest_gate.py`
- Modify: `src/idx_signal/backtest/baseline.py`, `.../backtest/store.py`, `.../backtest/report.py`, `src/idx_signal/cli.py`, `transform/models/backtest/_backtest.yml`, `transform/models/backtest/fct_strategy_performance.sql`
- Test: `tests/test_backtest_baseline.py`, `tests/test_backtest_store.py`, `tests/test_backtest_report.py`, `tests/test_transform.py`

**Interfaces:**
- Consumes: `Strategy.on_trial`
- Produces: `gate.day_mean(trades: pd.DataFrame) -> float` (needs `entry_signal_date`, `net_return`; NaN when empty)
- Produces: `gate.rule_gate(trades, baseline, strategies: dict[str, type[Strategy]] = STRATEGIES) -> pd.DataFrame`, one row per strategy, columns `GATE_COLUMNS = ["strategy", "on_trial", "trades", "signal_days", "win_rate", "mean_net", "day_mean_net", "years_judged", "years_positive", "random_high_mean_net", "random_high_day_mean_net", "busiest_days_share", "passes", "fail_reason"]`
- Produces: `chance_baseline` rows gain `mean_net` and `day_mean_net`; `write_results(con, result, baseline, gate, *, ...)` writes `backtest.rule_gate`

- [ ] **Step 1: Write the failing tests** in `tests/test_backtest_gate.py`. Helper `trades(year_nets: dict[int, list[float]], per_day=1)` builds closed trades; `luck(mean, day_mean)` builds 20 repeats.

```python
GOOD = {y: [0.02] * 40 for y in (2023, 2024, 2025, 2026)}


def reason(t, b=luck(0.0, 0.0)):
    return rule_gate(t, b, {"toy": Toy}).iloc[0][["passes", "fail_reason"]].tolist()


def test_good_rule_passes():
    assert reason(trades(GOOD)) == [True, None]


def test_three_good_years_of_four_are_enough_and_two_are_not():
    assert reason(trades(GOOD | {2026: [-0.01] * 40}))[0]
    assert reason(trades(GOOD | {2025: [-0.01] * 40, 2026: [-0.01] * 40})) == [
        False,
        "made money in 2 of 4 years, needs 3",
    ]


def test_year_with_29_trades_does_not_count():
    few = GOOD | {2025: [0.02] * 29, 2026: [-0.01] * 40}
    assert reason(trades(few)) == [False, "made money in 2 of 3 years, needs 3"]


def test_fewer_than_three_judged_years_cannot_pass():
    assert reason(trades({2025: [0.02] * 40, 2026: [0.02] * 40})) == [
        False,
        "only 2 test years have 30 trades, needs 3",
    ]


def test_only_the_last_four_test_years_count():
    old = {y: [0.05] * 40 for y in (2021, 2022)}
    weak = {
        2023: [0.02] * 40,
        2024: [0.02] * 40,
        2025: [-0.01] * 40,
        2026: [-0.01] * 40,
    }
    assert reason(trades(old | weak))[1] == "made money in 2 of 4 years, needs 3"


def test_one_busy_day_lifts_the_mean_but_not_the_day_mean():
    # every year: 60 trades at +5% on one day, 30 single-trade days at -1%
    row = rule_gate(busy_days(), luck(0.0, 0.0), {"toy": Toy}).iloc[0]
    assert row.mean_net > 0 > row.day_mean_net and not row.passes


def test_overall_loss_fails_even_with_three_good_years():
    assert reason(trades(GOOD | {2026: [-0.9] * 40})) == [
        False,
        "average trade or average day not above zero",
    ]


@pytest.mark.parametrize("b", [luck(0.03, 0.0), luck(0.0, 0.03)])
def test_must_beat_the_best_random_repeat_on_both_measures(b):
    assert reason(trades(GOOD), b) == [False, "not better than random dates"]


def test_open_trades_are_ignored_and_a_rule_without_trades_gets_a_row():
    empty = trades(GOOD).assign(exit_reason="open_at_end")
    row = rule_gate(empty, luck(0.0, 0.0), {"toy": Toy}).iloc[0]
    assert row.trades == 0 and not row.passes
```

Also: `test_backtest_baseline.py` checks that a repeat's `mean_net` and `day_mean_net` equal values worked out by hand for one stock, and `pairs_qualified` is unchanged; `test_backtest_store.py` that `rule_gate` is written, replaced and rolled back with the rest; `test_backtest_report.py` that the report has a "Which rules pass the gate" table with the fail reason; `test_transform.py` that a pair with `pair_qualified` and `strategy_qualified` has `may_signal = false` when its rule is `on_trial`, and is unchanged otherwise.

- [ ] **Step 2: Run them and see them fail.** Run: `uv run pytest tests/test_backtest_gate.py -q`. Expected: `ModuleNotFoundError: idx_signal.backtest.gate`.

- [ ] **Step 3: Implement**

- Constants in `gate.py`: `MIN_YEAR_TRADES = 30`, `YEARS_JUDGED = 4`, `MIN_POSITIVE_YEARS = 3`, `BUSY_DAYS = 10`.
- Years are the numeric folds. Take the last 4 folds present in `trades` over **all** rules, so a rule idle for a year does not get an older year instead.
- Checks run in the order of the reasons above: judged years, positive years, overall, random. `fail_reason` is the first failure. `years_judged` counts years with at least 30 trades.
- "Better than random" is strictly above the highest repeat; a missing random value fails.
- `fct_strategy_performance.sql`: left join `source('backtest', 'rule_gate')` on strategy; `may_signal = pair_qualified and strategy_qualified and not coalesce(on_trial, false)`. Update the header comment and the yml description.
- `idx backtest`: call `rule_gate(result.trades, baseline)`; the summary line gains ", N of M rules pass the gate".

- [ ] **Step 4: Run the full suite.** Expected: all pass.

- [ ] **Step 5: Commit.** `feat: judge whole rules with a gate`

---

### Task 3: Trial tables and the trial snapshot

**Files:**
- Modify: `src/idx_signal/signals/store.py`, `src/idx_signal/signals/snapshot.py`, `src/idx_signal/cli.py`
- Test: `tests/test_signals_store.py`, `tests/test_signals_snapshot.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `rule_gate` frame (`strategy`, `passes`, `trades`, `win_rate`, `mean_net`)
- Produces: `snapshot.build_trial_snapshot(gate, fold_params, companies, data_end: date) -> pd.DataFrame` with `SNAPSHOT_COLUMNS`
- Produces in `store.py`: keyword `trial: bool = False` on `write_snapshot`, `read_snapshots`, `read_snapshot_runs`, `read_decisions`, `write_positions`; new `record_trial_day(con, trading_date: date, decisions: pd.DataFrame) -> None` and `read_trial_days(con) -> pd.DataFrame` (`trading_date`, `logged_at`)

- [ ] **Step 1: Write the failing tests**

```python
def test_trial_snapshot_has_every_tradable_stock_of_passing_rules_only():
    snap = build_trial_snapshot(GATE, PARAMS, companies(
        AAAA={}, BBBB={"board": "Pemantauan Khusus"}, CCCC={"is_delisted": True},
        DDDD={"has_prices": False}), DATA_END)
    assert list(zip(snap["strategy"], snap["ticker"])) == [("rsi_weak_market", "AAAA")]

def test_trial_snapshot_quotes_the_whole_rules_record():
    row = build_trial_snapshot(GATE, PARAMS, companies(AAAA={}), DATA_END).iloc[0]
    assert (row.oos_trades, row.win_rate, row.mean_net) == (674, 0.6, 0.057)

def test_an_old_rule_that_passes_is_tracked_too():
    # GATE with ma_cross passing as well -> snap["strategy"] has both names

def test_no_passing_rule_gives_an_empty_snapshot_with_columns():
    # snap.empty and list(snap.columns) == SNAPSHOT_COLUMNS

def test_trial_writes_never_touch_live_tables(con):
    write_live_fixture(con); before = dump(con, LIVE_TABLES)
    write_snapshot(con, snap, "r", data_end=DAY, trial=True)
    record_trial_day(con, NEXT, decisions)
    write_positions(con, positions, POSITION_TYPES, trial=True)
    assert dump(con, LIVE_TABLES) == before

def test_trial_snapshot_is_refused_once_a_later_trial_day_is_logged(con):
    # record_trial_day(NEXT), then write for DAY -> False, rows unchanged

def test_a_sent_digest_does_not_refuse_the_trial_snapshot(con):
    # record_digest(NEXT), then write for DAY with trial=True -> True

def test_record_trial_day_rolls_back_both_tables_on_error(con):
    # decisions frame without "ticker" raises; trial_days and trial_decisions empty
```

In `test_cli.py`: `idx backtest` writes the live and the trial snapshot in one transaction (make the trial write raise; neither snapshot and no backtest table changes), and prints counts only.

- [ ] **Step 2: Run them and see them fail.** Run: `uv run pytest tests/test_signals_store.py tests/test_signals_snapshot.py -q`. Expected: import errors.

- [ ] **Step 3: Implement.** Trial tables reuse the live column dicts in `TABLES`; `trial_days` is `{"trading_date": "DATE", "logged_at": "TIMESTAMP"}`. `write_snapshot(trial=True)` checks `trial_days` instead of `digests`. A rule without eligible live parameters is left out. The live and trial snapshots are written independently: a refusal of one must not stop the other.

- [ ] **Step 4: Run the full suite.** Expected: all pass.

- [ ] **Step 5: Commit.** `feat: trial snapshot in its own tables`

---

### Task 4: `idx trial` and `fct_trial_signal`

**Files:**
- Create: `src/idx_signal/signals/trial.py`, `tests/test_signals_trial.py`, `transform/macros/signal_lifecycle.sql`, `transform/models/trial/fct_trial_signal.sql`, `transform/models/trial/_trial.yml`
- Modify: `src/idx_signal/signals/run.py`, `src/idx_signal/transform.py`, `src/idx_signal/cli.py`, `src/idx_signal/pipeline.py`, `transform/dbt_project.yml`, `transform/models/signals/fct_signal.sql`
- Test: `tests/test_signals_mart.py`, `tests/test_signals_end_to_end.py`, and the four test files that spell out the dbt excludes

**Interfaces:**
- Consumes: Task 3's store functions; `replay()` unchanged
- Produces: `trial.run_trial(con_factory, *, today: date, target: str, dbt=build_with_packages) -> TrialSummary`; `TrialSummary(status: str, days_logged: int = 0, new_entries: int = 0, open_positions: int = 0)` with status `"no_snapshot"`, `"logged"` or `"up_to_date"`; `trial.summary_line(summary) -> str`
- Produces in `run.py`: `pending_days(trading_days, first_snapshot, last_done) -> list[date]` and `read_inputs(con_factory, today, *, trial=False)`, both used by `run_signals` and `run_trial`
- Produces in `transform.py`: `DAILY_EXCLUDES = ["--exclude", "tag:backtest", "--exclude", "tag:signals", "--exclude", "tag:trial"]`, used by every daily build

- [ ] **Step 1: Write the failing tests** in `tests/test_signals_trial.py`, reusing the hand-made warehouse of `test_signals_run.py` (move its builders to `tests/signals_fixtures.py`).

```python
def test_first_run_logs_every_pending_day_and_tracks_positions(wh):
    # trial_days == DAYS after SNAPSHOT_END; one closed and one waiting position
def test_rerun_changes_nothing(wh):
    run_trial(...); first = dump(wh, TRIAL_TABLES_WITHOUT_TIMES)
    assert run_trial(...).status == "up_to_date"
    assert dump(wh, TRIAL_TABLES_WITHOUT_TIMES) == first

def test_logged_day_survives_rewritten_prices(wh):
    # after logging the entry day, flatten adj_close so the spike disappears
    assert entry_id in trial_positions(wh)["signal_id"].tolist()

def test_a_newer_empty_snapshot_stops_entries_but_not_exits(wh):
    # empty run between entry and exit: the position closes, the second spike is ignored
def test_without_a_trial_snapshot_it_succeeds_and_writes_nothing(wh):
    assert run_trial(...).status == "no_snapshot"

def test_live_tables_are_untouched(wh):
    # dump(wh, LIVE_TABLES) is equal before and after
def test_summary_has_counts_and_no_ticker(wh):
    assert "AAAA" not in summary_line(run_trial(...))

def test_trial_module_cannot_send():
    tree = ast.parse(Path(trial.__file__).read_text())
    names = {a.name for n in ast.walk(tree)
             if isinstance(n, ast.Import | ast.ImportFrom) for a in n.names}
    modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any("telegram" in (m or "") for m in modules | names)
    assert "requests" not in names
```

In `test_signals_mart.py`: `fct_trial_signal` built from the same rows as `fct_signal` gives the same table; an empty `trial_positions` builds; the daily build passes without trial tables. In `test_signals_end_to_end.py`: snapshot, `run_trial`, real dbt, one row in `marts.fct_trial_signal`.

- [ ] **Step 2: Run them and see them fail.** Expected: `ModuleNotFoundError: idx_signal.signals.trial`.

- [ ] **Step 3: Implement**

- `run_trial`: for each pending day, replay as of that day, `record_trial_day(day, decisions_for_day(positions, day))`; then a final replay on all data, `write_positions(trial=True)`, `dbt build --select tag:trial`. As in `run_signals`, positions are rebuilt even when nothing was pending. A dbt failure raises `SignalsFailed`.
- `fct_signal.sql`'s body moves into macro `signal_lifecycle(positions)`; both models call it. Comments move with it.
- `idx trial --target dev|prod`: day is `config.last_evening_jakarta()`; same clean one-line errors as `idx signals`; prints `Trial: 1 day logged, 3 new entries, 12 open positions.`, `Trial: up to date, 12 open positions.` or `Trial: no snapshot yet, starts after the next backtest.`

- [ ] **Step 4: Run the full suite.** Expected: all pass, with no test of `run_signals` changed in what it asserts.

- [ ] **Step 5: Commit.** `feat: track passing rules live without sending them`

---

### Task 5: Run it every evening

**Files:**
- Modify: `.github/workflows/daily.yml`, `docs/setup/telegram.md`
- Test: `tests/test_workflows.py`

**Interfaces:**
- Consumes: `idx trial --target prod`
- Produces: step "Track rules on trial" (`id: trial`) right after "Send signals", with `MOTHERDUCK_TOKEN` only

- [ ] **Step 1: Write the failing tests**

```python
def test_trial_runs_after_the_digest_with_only_the_motherduck_token():
    names = [s.get("name") for s in steps(load("daily.yml"), "run")]
    assert names.index("Track rules on trial") == names.index("Send signals") + 1
    step = _step("Track rules on trial")
    assert step["run"] == "uv run idx trial --target prod"
    assert set(step["env"]) == {"MOTHERDUCK_TOKEN"}
```

Extend `test_alert_reason_follows_step_outcomes` with a `trial` outcome: pipeline and signals `success`, trial `failure` gives `trial tracking (tonight's digest was sent)`; trial `cancelled` gives `job timed out or was cancelled`; every existing case is unchanged with trial `skipped`.

`test_daily_keeps_failure_summary_last_and_headers_list_secrets` then counts 7 uses of `secrets.` instead of 6.

- [ ] **Step 2: Run and see them fail.** Run: `uv run pytest tests/test_workflows.py -q`.
- [ ] **Step 3: Implement**; add the new reason to the troubleshooting list in `telegram.md`: the digest is fine, the trial catches up on the next run.
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit.** `ci: track rules on trial after the digest`

---

### Task 6: Dashboard

**Files:**
- Modify: `dashboard/queries.py`, `dashboard/pages/strategies.py`, `dashboard/pages/live.py`, `dashboard/pages/stock.py`
- Test: `tests/dashboard/conftest.py`, `tests/dashboard/test_queries.py`, `tests/dashboard/test_pages.py`

**Interfaces:**
- Consumes: `backtest.rule_gate`, `marts.fct_trial_signal` (same columns as `fct_signal`), `signals.trial_snapshot_runs`
- Produces: `queries.rule_gate(cur)`; `queries.trial_start(cur) -> date | None` (first trial snapshot's `data_end`); `queries.trial_results(cur)` with columns `kind` (`"trial"`/`"live"`), `strategy`, `signals`, `held`, `closed`, `win_rate`, `mean_net`, `day_mean_net`, `ihsg_mean`; `queries.TRIAL_MIN_TRADES = 20`

- [ ] **Step 1: Write the failing tests**

```python
def test_trial_results_compare_like_with_like(trial_db):
    # live signals on or before trial_start are left out;
    # ihsg_mean = last IHSG close before entry -> last IHSG close before exit
def test_entries_rejected_by_the_estimate_are_not_counted(trial_db):
    # a "liquidity_estimate" row changes none of the counts

def test_missing_gate_and_trial_tables_give_empty_frames(full_db):
    # rule_gate and trial_results empty with their columns; trial_start None

def test_strategies_say_whether_each_rule_passes(trial_db, monkeypatch):
    # "Rule test: **passed**" / "Rule test: **failed**, made money in 2 of 4 years, needs 3"
def test_live_trial_block_says_too_early_below_twenty_closed(trial_db, monkeypatch):
    # 19 closed: "Too early to say" and no win rate

def test_live_trial_block_compares_once_enough_closed(trial_db, monkeypatch):
    # 20 closed: both kinds with win rate, average, day average and IHSG

def test_pages_work_before_the_first_gate_and_trial(full_db, monkeypatch):
    # every page renders; no "Rule test" line and no trial header

def test_stock_new_rule_is_never_called_qualified(trial_db, monkeypatch):
    # shows "Not sent: new rule under test"; "Not qualified: qualified" nowhere
```

- [ ] **Step 2: Run and see them fail.** Run: `uv run pytest tests/dashboard -q`.

- [ ] **Step 3: Implement**

- `pair_stats`: the reason starts with `WHEN may_signal THEN 'qualified'`; a pair that qualifies but may not signal gets `'new rule under test'`.
- Stock page: label "Not sent: new rule under test" for that reason, and under the checks of any `on_trial` rule "This is a new rule under test: it sends nothing, whatever this stock's record." instead of "Those three decide whether it may signal."
- Strategies page: one "Rule test" line per card; a `:blue-badge[On trial, not sent]` only when the gate row has both `on_trial` and `passes` (an old rule that passes still sends its live signals); caption explaining the test in one sentence.
- Live page: header "Rules on trial, not sent" below the live results. Below 20 closed trades: "Too early to say" with the progress drawing. From 20: win rate, average, average per signal day and IHSG, trial next to live. No per-stock list.

- [ ] **Step 4: Run the full suite**, then look at Strategies, Live and Stock with the `dashboard-local` preview at phone and desktop width, light and dark, with and without trial tables.
- [ ] **Step 5: Commit.** `feat(dashboard): rule test and trial results`

---

### Task 7: Real-data check and study notes

**Files:**
- Create: `docs/study/phase-5c.md`
- Modify: `README.md`, `docs/study/phase-4.md` (known limits: link to the gate)

- [ ] **Step 1: Run it on the local warehouse** (`--target dev`; production is not touched).

```bash
uv run idx backtest --target dev && uv run idx trial --target dev && uv run idx backtest-report --target dev
```

Expected: the five old rules keep the trade counts of the previous local report; `rsi_weak_market` passes; the trial says it has no days yet. If another rule passes or `rsi_weak_market` fails, stop and report it: do not adjust the gate.

- [ ] **Step 2: Time a trial evening.** Copy the local warehouse, set the trial snapshot's `data_end` back 5 trading days in the copy, run `idx trial --target dev` against it, and record the seconds per pending day. Target: under 3 minutes for a normal evening.

- [ ] **Step 3: Write `docs/study/phase-5c.md`** in the style of `phase-5b.md`: what was wrong with judging single stocks, mean against day mean with a worked example, why the filters were chosen after seeing the data and what the trial fixes, walk through the code, promotion criteria copied from the spec, and five interview questions. Use the real numbers from Step 1.

- [ ] **Step 4: Full check.** `uv run ruff format --check && uv run ruff check && uv run pytest -q`. Scan the branch diff for tickers and tokens.

- [ ] **Step 5: Commit.** `docs: study notes for the rule gate and the trial`

---

## After the merge (owner decides)

- Nothing happens on production until the next `idx backtest` there. The scheduled one is 1 January 2027.
- Starting sooner means running the monthly workflow by hand. That also refreshes the **live** pairs, as every monthly run does, so ask the owner first.
- After that run: confirm `rule_gate` has seven rows, the live snapshot has no trial rule, the dashboard check passes, and the next evening logs its first trial day.
