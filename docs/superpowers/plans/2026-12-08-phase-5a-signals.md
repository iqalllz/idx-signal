# Phase 5a: Daily Signals and Telegram Digest — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every trading evening, replay the qualified strategy × stock pairs
through the phase 4 engine, send a Telegram digest of new entries, exits and
results, and keep a `fct_signal` lifecycle mart.

**Architecture:** A new package `src/idx_signal/signals/`. The monthly
backtest appends a snapshot (live params + qualified pairs + track record)
keyed by `data_end`. Each evening `idx signals` replays every snapshot's
pairs with `simulate()` (entry flags masked to the snapshot's window, flags of
already-digested days taken from the append-only decision log), writes
`signals.positions`, builds one digest per pending trading day, sends it, logs
what it announced, then builds `fct_signal` with dbt. A final workflow step
sends a Telegram alert when anything failed.

**Tech Stack:** Python 3.13, pandas/numpy, DuckDB/MotherDuck, dbt-duckdb,
typer, `requests` (Telegram Bot API over HTTPS), pytest + `responses`, GitHub
Actions.

**Spec:** `docs/superpowers/specs/2026-12-08-phase-5a-signals-design.md`
(parents: `2026-12-08-phase-4-backtest-design.md`,
`2026-12-06-idx-data-platform-design.md`).

## Global Constraints

- The engine (`backtest/engine.py`) is the **only** place that decides fills,
  ARA/ARB, lots, liquidity, fees, time stops and returns. New code may mask
  flags and read results, never re-implement those rules.
- Phase 4 behaviour is unchanged: every existing test passes untouched; new
  engine parameters default to the old behaviour.
- A signal day *t* uses the latest snapshot with `data_end` < *t*.
- Digested days' entry/exit flags come from `signals.decisions`, never
  recomputed.
- `signals.snapshots`, `signals.decisions`, `signals.digests` are
  append-only (snapshot replace allowed only when no digest has used it);
  `signals.positions` is replaced in full, in one transaction.
- Fixed disclaimer, verbatim, at the end of every digest:
  `Strategy output based on past data. Not investment advice.`
- Telegram message limit: 4,096 characters; split only between lines.
- Liquidity label: estimated position / adv20 at the signal row: `< 0.01`
  → `deep`, `0.01–0.05` → `thin`; above 0.05 or zero lots → not sent
  (`not_filled`, reason `liquidity_estimate` / `zero_lots_estimate`).
- Secrets: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (env / GitHub secrets;
  laptop Keychain services `idx-signal-telegram-token`,
  `idx-signal-telegram-chat`). Never printed, logged, or put in exception
  text (the Bot API URL contains the token).
- Public output (stdout in Actions, `$GITHUB_STEP_SUMMARY`) shows counts
  only, never tickers.
- Every dbt build outside the signal step adds `--exclude tag:signals`.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  `uv run ruff format --check`, `uv run ruff check`, `uv run pytest -q` pass
  after every task.

## Review Focus

1. **A rerun on the same evening** (manual re-dispatch after success): must
   send nothing new and change no logged decision.
2. **The monthly backtest landing between two digests** with different live
   params: positions opened under the old snapshot keep the old exit rule;
   no double position on the same pair.
3. **Telegram failing** (bad token, network down, HTTP 429): error text
   contains no token; nothing is logged as sent; the job fails so the alert
   step runs.
4. **First evening after go-live with an empty `signals` schema** (tables
   missing): the job creates them and works; the daily dbt build does not
   fail on the missing source.
5. **A weekday with no new prices**: listed holiday → quiet exit 0; not
   listed → exit 1 with a reason; a year the holiday seed does not cover →
   treated as "not listed" and the summary says the seed needs a new year.

Each is pinned by a test in the owning task (marked **[RF n]**).

---

### Task 1: Engine additions for live tracking

**Files:**
- Modify: `src/idx_signal/backtest/engine.py`
- Test: `tests/test_backtest_engine.py` (append)

**Interfaces:**
- Produces:
  - `size_position(price: float, adv20_at_signal: float) -> tuple[int, str | None]`
    → `(shares, None)` or `(0, "zero_lots" | "liquidity")`; `simulate()` uses
    it for its own lot/liquidity checks (same order as today: zero lots, then
    liquidity; NaN adv20 → `"liquidity"`).
  - `@dataclass SkipEvent: signal_date: date; reason: str` — reasons
    `ara_no_fill`, `liquidity`, `zero_lots`, `no_trade_day`, `pending`
    (entry signal on the last row: fill not yet possible).
  - `simulate(..., live: bool = False, delisted: bool = False, events: list[SkipEvent] | None = None)`.
    When `events` is a list, every skipped/pending entry signal is appended.
    When `live` is True and a position has no exit fill by the last row:
    if `delisted` → existing forced-exit logic; otherwise a `Trade` with
    `exit_date=None, exit_price=None, net_return=None, gross_return=None,
    exit_idx=None`, `exit_reason="exit_pending"` with `exit_signal_date` set
    if the sell was decided, else `exit_reason="open"` and
    `exit_signal_date=None`. `Trade` fields become `Optional` accordingly.

- [ ] **Step 1: Write failing tests**

```python
def test_size_position_matches_engine_rules():
    assert size_position(1000.0, 1e12) == (10_000, None)
    assert size_position(200_000.0, 1e12) == (0, "zero_lots")
    assert size_position(1000.0, 1e8) == (0, "liquidity")  # 10M > 5% of 100M
    assert size_position(1000.0, float("nan")) == (0, "liquidity")


def test_skip_events_agree_with_skip_counts():  # build a frame with one ARA open, one no-trade fill day, one illiquid signal
    events = []
    trades, skips = simulate(prices, entries, exits, rules, events=events)
    assert Counter(e.reason for e in events) == {
        "ara_no_fill": 1,
        "no_trade_day": 1,
        "liquidity": 1,
    }
    assert skips == SkipCounts(ara_no_fill=1, liquidity=1, zero_lots=0, no_trade_day=1)


def test_entry_on_last_row_is_pending_event():
    events = []
    simulate(prices, entries_last_row, no_exits, rules, live=True, events=events)
    assert events == [SkipEvent(prices["date"].iloc[-1], "pending")]


def test_live_mode_leaves_position_open():
    trades, _ = simulate(
        prices, entry_on_row_2, no_exits, rules, live=True, data_end=last_date
    )
    assert (
        trades[-1].exit_reason == "open"
        and trades[-1].exit_date is None
        and trades[-1].net_return is None
    )


def test_live_mode_exit_decided_on_last_row_is_pending():
    trades, _ = simulate(
        prices, entry_row_2, exit_on_last_row, rules, live=True, data_end=last_date
    )
    assert (
        trades[-1].exit_reason == "exit_pending"
        and trades[-1].exit_signal_date == last_date
    )


def test_live_mode_suspended_stock_stays_open():  # last rows has_trade False, not delisted
    trades, _ = simulate(
        prices_suspended_tail, ..., live=True, delisted=False, data_end=last_date
    )
    assert trades[-1].exit_reason in ("open", "exit_pending")


def test_live_mode_delisted_stock_is_forced_exit():
    trades, _ = simulate(
        prices_delisted, ..., live=True, delisted=True, data_end=later_date
    )
    assert trades[-1].exit_reason == "forced_exit" and trades[-1].net_return is not None
```

- [ ] **Step 2:** `uv run pytest tests/test_backtest_engine.py -q` → new tests FAIL (import/attribute errors).
- [ ] **Step 3:** Implement in `engine.py`. `size_position` reads `BACKTEST_POSITION_IDR`, `LOT_SIZE`, `BACKTEST_MAX_ADV_SHARE` from config. Document the live mode in the module docstring.
- [ ] **Step 4:** `uv run pytest -q` → all PASS (phase 4 tests untouched).
- [ ] **Step 5:** Commit `feat(engine): live mode, skip events and shared position sizing`.

---

### Task 2: Trading-day freshness and the IDX holiday seed

**Files:**
- Create: `seeds/idx_holidays.csv` (columns `date,description`; IDX exchange holidays incl. *cuti bersama* for 2026, and 2027 if IDX has published it — verify from IDX's official announcement; cite the announcement number/URL in a `#` header comment and in the study guide)
- Create: `src/idx_signal/signals/__init__.py`, `src/idx_signal/signals/calendar.py`
- Test: `tests/test_signals_calendar.py`

**Interfaces:**
- Produces:
  - `load_holidays(path: Path | None = None) -> dict[date, str]` (skips `#` lines).
  - `@dataclass(frozen=True) Freshness: status: str; note: str` with status in `fresh | weekend | holiday | stale`.
  - `check_freshness(today: date, latest_trading_date: date | None, holidays: dict[date, str]) -> Freshness`.
    `fresh` when `latest_trading_date == today`; else weekend (Sat/Sun) /
    listed holiday; otherwise `stale`. When `today.year` has no rows in the
    seed, a `stale` note adds `holiday list does not cover <year>`.

- [ ] **Step 1: Tests**

```python
def test_fresh():
    assert check_freshness(d(2026, 12, 8), d(2026, 12, 8), {}).status == "fresh"


def test_weekend():
    assert check_freshness(d(2026, 12, 12), d(2026, 12, 11), {}).status == "weekend"


def test_listed_holiday():
    assert (
        check_freshness(
            d(2026, 12, 25), d(2026, 12, 24), {d(2026, 12, 25): "Christmas"}
        ).status
        == "holiday"
    )


def test_stale_weekday():
    assert (
        check_freshness(d(2026, 12, 8), d(2026, 12, 7), {d(2026, 1, 1): "x"}).status
        == "stale"
    )  # [RF 5]


def test_stale_uncovered_year_says_so():  # [RF 5]
    f = check_freshness(d(2028, 3, 1), d(2028, 2, 29), {d(2026, 1, 1): "x"})
    assert f.status == "stale" and "does not cover 2028" in f.note


def test_no_prices_at_all_is_stale():
    assert check_freshness(d(2026, 12, 8), None, {}).status == "stale"


def test_seed_parses_and_is_weekdays_only():
    h = load_holidays()
    assert h and all(day.weekday() < 5 for day in h)
```

- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS.
- [ ] **Step 5:** Commit `feat(signals): trading-day freshness check and IDX holiday seed`.

---

### Task 3: Snapshot building and the `signals` store

**Files:**
- Create: `src/idx_signal/signals/snapshot.py`, `src/idx_signal/signals/store.py`
- Modify: `src/idx_signal/backtest/store.py` (`write_results(..., before_commit: Callable[[DuckDBPyConnection], None] | None = None)`, called inside the transaction just before `COMMIT`)
- Modify: `src/idx_signal/cli.py` (`idx backtest` passes a `before_commit` that writes the snapshot; new command `idx signals-snapshot --target dev|prod`)
- Test: `tests/test_signals_snapshot.py`, `tests/test_signals_store.py`

**Interfaces:**
- Consumes: `walkforward.qualify(trades)`, `backtest.trades` / `fold_params` / `runs` columns (see `backtest/store.py`), `data.load_companies(con)` (`ticker, board, is_delisted, ...`), `STRATEGIES`, `Strategy.params_key()`.
- Produces:
  - `build_snapshot(trades: pd.DataFrame, fold_params: pd.DataFrame, companies: pd.DataFrame, data_end: date) -> pd.DataFrame`
    columns `data_end, strategy, params_key, params_json, ticker, oos_trades, win_rate, mean_net`.
    Rows: pairs with `pair_qualified & strategy_qualified`, the strategy's
    `fold == "live"` `params_key` not null, ticker not delisted and
    `board != "Pemantauan Khusus"`. `params_json` comes from the grid entry
    whose `params_key()` matches (no string parsing). `win_rate` = share of
    closed trades with `net_return > 0` (same closed-trade filter as
    `qualify`).
  - `store.SCHEMA = "signals"`; `ensure_tables(con)` (CREATE SCHEMA/TABLE IF NOT EXISTS for all four).
  - Table columns:
    - `snapshots`: `data_end DATE, run_id VARCHAR, created_at TIMESTAMP, strategy, params_key, params_json, ticker VARCHAR, oos_trades INTEGER, win_rate DOUBLE, mean_net DOUBLE`
    - `decisions`: `trading_date DATE, strategy VARCHAR, ticker VARCHAR, kind VARCHAR ('entry'|'exit'), snapshot_data_end DATE, logged_at TIMESTAMP`
    - `digests`: `trading_date DATE, sent_at TIMESTAMP, message_count INTEGER, late BOOLEAN, text VARCHAR` (the exact text sent, for `--resend`)
    - `positions`: see Task 4 output.
  - `write_snapshot(con, snapshot: pd.DataFrame, run_id: str) -> bool` — runs inside the caller's transaction (no BEGIN/COMMIT of its own); returns False and writes nothing if any `digests.trading_date > data_end` exists for that `data_end` while a snapshot with that `data_end` already exists; else deletes rows for that `data_end` and inserts.
  - `read_snapshots(con)`, `read_decisions(con)`, `read_digests(con) -> pd.DataFrame` (empty frames with the right columns when tables are empty).
  - `record_digest(con, trading_date, decisions: pd.DataFrame, text: str, message_count: int, late: bool)` — one transaction.
  - `write_positions(con, positions: pd.DataFrame)` — CREATE OR REPLACE in one transaction.

- [ ] **Step 1: Tests**

```python
def test_snapshot_keeps_only_qualified_live_pairs(): # 2 strategies; one pooled-negative -> excluded; one pair <15 trades -> excluded
    snap = build_snapshot(trades, fold_params, companies, d(2026,12,7))
    assert set(zip(snap.strategy, snap.ticker)) == {("ma_cross", "AAAA")}
    assert snap.params_key.iloc[0] == "fast=20,slow=100"
    assert json.loads(snap.params_json.iloc[0]) == {"fast": 20, "slow": 100}
def test_snapshot_excludes_delisted_and_special_monitoring(): ...
def test_snapshot_track_record_matches_qualify(): # oos_trades/mean_net equal qualify()'s; win_rate hand-computed 0.6
def test_open_at_end_trades_not_counted_in_win_rate(): ...
def test_write_snapshot_replaces_same_data_end_when_unused(): # write twice -> one set of rows, latest run_id
def test_write_snapshot_refuses_when_digest_used_it():
    # digests has 2026-12-08 > data_end 2026-12-07 -> second write returns False, rows unchanged
def test_ensure_tables_is_idempotent_on_empty_db():  # [RF 4]
def test_record_digest_is_atomic(): # make decisions insert fail -> no digests row either
def test_write_results_before_commit_rolls_back_together(): # callback raises -> backtest tables unchanged
```

- [ ] **Step 2:** run → FAIL. **Step 3:** implement; `idx backtest` builds the snapshot from `result.trades`, `result.fold_params`, `companies`, `data_end`, logs "Snapshot for <data_end> kept: digests already used it." when `write_snapshot` returns False. `idx signals-snapshot` reads `backtest.trades/fold_params/runs` + `dim_company` and writes in its own transaction. **Step 4:** run → PASS.
- [ ] **Step 5:** Commit `feat(signals): snapshots of qualified pairs and the signals store`.

---

### Task 4: Replay

**Files:**
- Create: `src/idx_signal/signals/replay.py`
- Test: `tests/test_signals_replay.py`

**Interfaces:**
- Consumes: Task 1 (`simulate(..., live=True, delisted=..., events=...)`, `size_position`, `SkipEvent`), Task 3 frames, `STRATEGIES`, `Rules`.
- Produces:
  - `replay(prices: dict[str, pd.DataFrame], snapshots: pd.DataFrame, decisions: pd.DataFrame, digested: set[date], delisted: set[str], rules: Rules, data_end: date) -> pd.DataFrame`
    — one row per entry signal on or after go-live, columns:
    `signal_id` (`f"{strategy}|{ticker}|{signal_date:%Y-%m-%d}"`), `strategy, ticker, params_key, snapshot_data_end, signal_date, status, not_filled_reason, entry_date, entry_price, shares, exit_signal_date, exit_reason, exit_date, exit_price, net_return, holding_days, est_adv_share, liquidity_label, oos_trades, win_rate, mean_net`.
    `status` ∈ `signalled` (pending event), `not_filled`, `open`, `exit_signalled` (`exit_pending`), `closed`.
    Not-filled reasons: engine's `ara_no_fill | liquidity | zero_lots | no_trade_day`, or `liquidity_estimate | zero_lots_estimate`.
  - Prices passed in may be truncated by the caller (catch-up replays "as of" day *d*).

Algorithm (the part the signatures do not determine):

```
for (strategy, ticker), rows in snapshots grouped, ordered by data_end:
    frame = prices[ticker]; dates = frame.date
    blocked_until_row = 0                 # entries before this row are masked
    for each snapshot row S (in data_end order):
        window = dates > S.data_end  &  dates <= next_data_end_of_any_snapshot (inf if none)
        entries, exits = STRATEGIES[strategy](**json.loads(S.params_json)).signals(frame)
        for digested days: entries[t] = (t, strategy, ticker, 'entry') in decisions
                           exits[t]   = (t, strategy, ticker, 'exit')  in decisions
        est_ok[t] = size_position(close_traded[t], adv20[t]) ok      # estimate at signal close
        record not-sent rows for entries & window & ~est_ok (non-digested days only)
        entries &= window & est_ok & (row >= blocked_until_row)
        trades, _ = simulate(frame, entries, exits, rules, live=True, delisted=ticker in delisted,
                             data_end=data_end, events=events, time_stop=strategy.time_stop())
        rows += trades (+ events as not_filled / signalled)
        blocked_until_row = last trade's exit_idx if closed, else len(frame)  # open position blocks the rest
```

"Next data_end of any snapshot" is the following snapshot in the global
snapshot list (not only those containing this pair), so a pair dropped by a
newer snapshot gets no new entries but its open position still exits.

- [ ] **Step 1: Tests** (toy strategy registered via monkeypatching `STRATEGIES`, hand-made frames)

```python
def test_entries_only_inside_snapshot_window(): # signals before S1.data_end+1 day ignored
def test_signal_day_uses_snapshot_with_data_end_strictly_before():  # signal ON S2.data_end belongs to S1
def test_position_from_s1_exits_under_s1_rule_after_s2_changes_params():  # [RF 2]
def test_pair_dropped_by_s2_still_exits():
def test_no_overlapping_positions_across_snapshots():  # [RF 2]
def test_estimate_failure_is_not_sent_and_never_fills(): # status not_filled, reason liquidity_estimate, no trade even if t+1 open is lower
def test_sent_entry_that_fails_at_real_open_is_not_filled_liquidity():
def test_replay_is_deterministic(): pd.testing.assert_frame_equal(replay(...), replay(...))
def test_sent_digest_stays_true():  # cut at t, record decisions for digested days, extend to t+5
    before = replay(cut_t); after = replay(cut_t5)
    assert set(before.signal_id) <= set(after.signal_id)
def test_logged_decisions_survive_changed_adjusted_prices():  # [anti-goal] alter adj_close so the entry would no longer fire; row still present
def test_unlogged_digested_day_has_no_entry():  # digested day, indicator fires, not in decisions -> no row
def test_suspended_stays_open_delisted_forced(): ...
def test_empty_snapshots_gives_empty_frame_with_columns():  # [RF 4]
```

- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS.
- [ ] **Step 5:** Commit `feat(signals): replay qualified pairs through the engine`.

---

### Task 5: `fct_signal` mart and dbt exclusions

**Files:**
- Create: `transform/models/signals/_signals.yml`, `transform/models/signals/fct_signal.sql`
- Modify: `transform/dbt_project.yml` (models `signals:` with `+tags: ["signals"]`, schema `marts` like backtest)
- Modify: `src/idx_signal/pipeline.py:116`, `src/idx_signal/cli.py:214`, `src/idx_signal/cli.py:313` — add `"--exclude", "tag:signals"`
- Test: `tests/test_transform.py` / `tests/test_pipeline.py` (exclusion args), new `tests/test_signals_mart.py` (dbt on fixture DB)

**Interfaces:**
- Consumes: source `signals.positions` (no source tests, like `_backtest.yml`), `marts.dim_company` (name, board), `marts.fct_daily_price` (latest close for `days_held` / mark-to-market).
- Produces: `marts.fct_signal`: all `positions` columns plus `company_name`, `board`, `position_value_idr = shares * entry_price`, `last_close`, `return_to_date` (closed → `net_return`; open → adjusted close ratio since entry, before sell fee). Tests: `signal_id` unique + not_null; `status` accepted_values (5 statuses).

- [ ] **Step 1: Tests**

```python
def test_daily_build_excludes_signals(monkeypatch): # capture run_dbt args in transform_op
    assert ["--exclude", "tag:backtest", "--exclude", "tag:signals"] == captured[1:]
def test_transform_and_bootstrap_exclude_signals(): ...  # same for cli transform / cloud-bootstrap
def test_fct_signal_builds_from_positions(tmp_path):  # fixture warehouse + a 3-row positions table
    assert run_dbt(["build", "--select", "tag:signals"], "dev")
    assert con.sql("select count(*) from marts.fct_signal").fetchone()[0] == 3
def test_daily_build_passes_without_signals_schema():  # [RF 4] fresh fixture DB, no signals tables, exclusion present -> build ok
```

- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat(dbt): fct_signal lifecycle mart; daily builds skip tag:signals`.

---

### Task 6: Digest text

**Files:**
- Create: `src/idx_signal/signals/digest.py`
- Modify: `src/idx_signal/backtest/strategies/base.py` and each strategy file — add `describe_exit(self) -> str` (one short sentence with the params, ending with the time stop, e.g. `"Sell when the 20-day MA crosses below the 100-day MA, or after 20 trading days."`)
- Test: `tests/test_signals_digest.py`, `tests/test_backtest_strategies.py` (append)

**Interfaces:**
- Consumes: Task 4 positions frame; prices dict (for last close / return so far).
- Produces:
  - `DISCLAIMER = "Strategy output based on past data. Not investment advice."`
  - `build_digest(day: date, positions: pd.DataFrame, prices: dict[str, pd.DataFrame], since: date | None, snapshot_date: date, late: bool, entry_open_passed: bool) -> list[str]`
    Sections in order: header (`IDX signals for <Mon 8 Dec 2026>`, prefixed `LATE (for <date>)` when late), **New entries** (status `signalled` with `signal_date == day`: ticker, strategy, params, last close, `describe_exit()`, record `N trades · win X% · mean +Y%`, liquidity label; with `entry_open_passed`, each says `entry open already passed`), **Exits** (exit_signalled with `exit_signal_date == day`, or still waiting on ARB: ticker, strategy, days held, return so far), **Results since last digest** (fills, not-filled with reason, closed with net return, where the event date is in `(since, day]`), footer (open positions count, snapshot date, `DISCLAIMER`). Empty sections are omitted; with no entries/exits/results the body is `No new signals.`
    Text uses Telegram HTML; every dynamic value goes through `html.escape`.
  - `split_messages(text: str, limit: int = 4096) -> list[str]` — splits on line boundaries only; each part ≤ limit; the disclaimer is in the last part.
  - `decisions_for_day(positions: pd.DataFrame, day: date) -> pd.DataFrame` — entries announced (`signalled`, signal_date == day) and exits announced (`exit_signalled`, exit_signal_date == day, not already logged) in the `signals.decisions` column layout.

- [ ] **Step 1: Tests**

```python
def test_every_digest_ends_with_disclaimer(): assert build_digest(...)[-1].rstrip().endswith(DISCLAIMER)
def test_empty_day_says_no_new_signals(): assert "No new signals." in "".join(build_digest(empty...))
def test_entry_line_has_track_record_and_label(): assert "15 trades" in text and "win 60%" in text and "deep" in text
def test_not_sent_rows_never_appear(): # liquidity_estimate row's ticker absent from text
def test_late_header_and_open_passed(): ...
def test_html_escaped(): # ticker "A&B" -> "A&amp;B"
def test_split_respects_limit_and_lines():
    parts = split_messages("\n".join(["x" * 100] * 100))
    assert all(len(p) <= 4096 for p in parts) and "\n".join(parts) == original
def test_decisions_for_day_lists_entries_and_exits(): ...
def test_every_strategy_describes_its_exit(): for cls in STRATEGIES.values(): assert "trading days" in cls(**cls.grid[0]).describe_exit()
```

- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat(signals): digest text and exit-rule descriptions`.

---

### Task 7: Telegram client

**Files:**
- Create: `src/idx_signal/signals/telegram.py`
- Test: `tests/test_signals_telegram.py` (uses `responses`)

**Interfaces:**
- Produces:
  - `class TelegramError(RuntimeError)` — message never contains the token or the request URL.
  - `credentials_from_env() -> tuple[str, str]` — reads `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`; raises `TelegramError("Telegram is not configured: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")`.
  - `send_messages(token: str, chat_id: str, messages: list[str], *, session: requests.Session | None = None) -> int` — POST `https://api.telegram.org/bot<token>/sendMessage` with `chat_id, text, parse_mode="HTML", disable_web_page_preview=True`, timeout 20 s, in order; on HTTP 429 waits `retry_after` (cap 30 s) once and retries; any other non-2xx or `ok: false` or network error → `TelegramError(f"Telegram rejected message {i} of {n} (HTTP {status})")` / `("Telegram unreachable ({ExceptionClassName})")`. Returns the count sent.

- [ ] **Step 1: Tests** (`TOKEN = "123:SECRET-abc"`)

```python
def test_sends_in_order_with_html(): ...  # 2 calls, bodies checked
def test_http_error_has_no_token(): with pytest.raises(TelegramError) as e: ...; assert "SECRET" not in str(e.value) and "SECRET" not in repr(e.value.__cause__ or "")  # [RF 3]
def test_network_error_has_no_token(): # responses raises ConnectionError whose text includes the URL  [RF 3]
def test_429_retried_once(): ...
def test_missing_env_raises_clear_error(): ...
```

Raise with `from None` so the original exception (which carries the URL) is not chained.

- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat(signals): Telegram Bot API client with token-safe errors`.

---

### Task 8: `idx signals`, `idx alert`, orchestration

**Files:**
- Create: `src/idx_signal/signals/run.py`
- Modify: `src/idx_signal/cli.py`
- Test: `tests/test_signals_run.py`, `tests/test_signals_end_to_end.py`

**Interfaces:**
- Consumes: everything above; `data.load_prices/load_ihsg/load_companies`; `config.today_jakarta()`; `transform.run_dbt`.
- Produces:
  - `run_signals(con_factory: Callable[[], DuckDBPyConnection], *, today: date, send: bool, sender: Callable[[list[str]], int] | None, target: str) -> RunSummary`
    `@dataclass RunSummary: status: str; digests_sent: int; new_entries: int; exits: int; open_positions: int; note: str`.
  - CLI:
    - `idx signals --target dev|prod [--send/--no-send] [--resend] [--date YYYY-MM-DD]` — default `--send` on prod, `--no-send` on dev.
    - `idx alert --reason TEXT` — sends `"⚠️ No digest today: <reason>. See the GitHub run."` via env credentials; exit 0 even if Telegram fails (prints the token-safe error) so it never hides the original failure.

Flow of `run_signals`:
1. Connect, `ensure_tables`, load prices/ihsg/companies, snapshots, decisions, digests; close.
2. `check_freshness(today, ihsg.date.max(), load_holidays())`: `weekend`/`holiday` → status `quiet`, summary note, exit 0; `stale` → raise `SignalsFailed(note)` (CLI exit 1). No snapshots → `SignalsFailed("no snapshot: run idx signals-snapshot")`.
3. Pending days = trading dates `> first snapshot data_end`, `> last digest date`, `<= latest trading date`, oldest first. None → status `already_sent` (nothing sent) **[RF 1]**.
4. For each pending day *d*: `replay` on prices truncated to `<= d` with `digested` = sent days; `build_digest(..., late = d < latest, entry_open_passed = d < latest)`; if `send`: `sender(split_messages(...))`, then `record_digest(...)` with `decisions_for_day`. If not `send`: print to stdout, record nothing. A `TelegramError` stops the loop and raises (later days stay pending).
5. Final replay on full data (digested set now updated) → `write_positions` → `run_dbt(["build", "--select", "tag:signals"], target)`.
6. Public summary line (stdout + `$GITHUB_STEP_SUMMARY`): `Signals: <n> digests sent, <e> new entries, <x> exits, <o> open positions.` — counts only.
- `--resend --date D`: read `digests.text` for D, re-send, do not touch decisions.

- [ ] **Step 1: Tests** (fake `sender` collecting messages; fixture warehouse from `tests/dbt_fixtures.py` + a hand-written snapshot)

```python
def test_rerun_same_evening_sends_nothing():  # [RF 1]
    run_signals(..., send=True, sender=s1); r = run_signals(..., send=True, sender=s2)
    assert s2.calls == [] and r.status == "already_sent"; decisions unchanged
def test_two_missed_days_send_two_digests_oldest_first_marked_late(): ...
def test_telegram_failure_logs_nothing_and_raises():  # [RF 3]
def test_holiday_is_quiet_and_stale_raises():  # [RF 5]
def test_no_send_prints_and_records_nothing(capsys): ...
def test_summary_has_counts_not_tickers(capsys): assert "AAAA" not in out
def test_first_run_on_empty_signals_schema_works():  # [RF 4]
def test_resend_uses_stored_text(): ...
def test_alert_never_exits_nonzero_and_hides_token(): ...
```

`tests/test_signals_end_to_end.py`: fixture warehouse → `idx signals-snapshot --target dev` equivalent → `run_signals(send=False)` → `fct_signal` has rows (proves the seams, like phase 4's end-to-end test).

- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** `uv run pytest -q` PASS.
- [ ] **Step 5:** Commit `feat(signals): idx signals and idx alert commands`.

---

### Task 9: Workflow steps

**Files:**
- Modify: `.github/workflows/daily.yml`
- Test: `tests/test_workflows.py` (append)

**Interfaces:** after "Run daily pipeline":
- Step `Send signals`: `uv run idx signals --target prod`, env `MOTHERDUCK_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` from secrets (this step only).
- Step `Telegram alert`: `if: failure()`, `uv run idx alert --reason "the daily job failed"`, env only the two Telegram secrets.
- Keep the existing `Summarise failure` step; update the header comment's "Required repository configuration" with the two new secrets.

- [ ] **Step 1: Tests**

```python
def test_daily_sends_signals_after_pipeline(): # order: pipeline step index < signals step index
def test_telegram_secrets_only_on_signal_and_alert_steps(): ...
def test_alert_step_runs_on_failure_without_motherduck_token(): ...
```

- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Commit `ci: send signals and Telegram alerts from the daily job`.

---

### Task 10: Setup guide, study guide, README

**Files:**
- Create: `docs/setup/telegram.md` — BotFather bot, private group, add bot, get chat id (`getUpdates` via a command that reads the token from Keychain, prints only the chat id), store both in Keychain with the `read -rs` → `security -i` method from `docs/setup/motherduck.md`, add both GitHub secrets with `gh secret set` reading from Keychain, test with `idx alert --reason test`. Bootstrap: `idx signals-snapshot --target prod` once.
- Create: `docs/study/phase-5a.md` — what was built; key files walk; why replay + frozen decisions (adjusted-price rewrites), why `data_end` < t, why estimate at close, why send-then-log; holiday seed source; 5–10 interview Q&As.
- Modify: `README.md` — phase 5a in the status list and architecture.
- Test: none beyond `ruff format --check` (markdown code blocks).

- [ ] Write, run `uv run ruff format --check && uv run pytest -q`, commit `docs: phase 5a setup and study guides`.
