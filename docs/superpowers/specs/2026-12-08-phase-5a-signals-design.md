# Phase 5a design: Daily signals and the Telegram digest

Date: 2026-12-08. Parent spec:
`docs/superpowers/specs/2026-12-06-idx-data-platform-design.md` (sections
"Daily signals", "Users and access", Phases → 5). Builds on
`docs/superpowers/specs/2026-12-08-phase-4-backtest-design.md`. Where this
document is silent, those rule.

## Intent

Every trading evening, tell the owner and a few friends which strategy ×
stock pairs that **earned the right to signal** in the backtest fired today,
follow each signal as a virtual position until it exits, and record what it
really returned. The owner must be able to say in an interview: "live
signals and live results come from exactly the code that was backtested."

**Demo:** a real digest arriving in the private Telegram group after the
daily run, and `fct_signal` in MotherDuck showing positions opening and
closing.

## Scope split (owner chose)

Phase 5 is shipped in two parts, each its own branch and pull request:
- **5a (this document):** the signal job, virtual-position tracking,
  `fct_signal`, the Telegram digest, alerts, study guide.
- **5b (later, own design):** the Streamlit dashboard on Streamlit Community
  Cloud as a private app, viewers invited by email (owner chose A). 5b only
  reads the tables 5a writes, so nothing here should assume a UI.

## Goals

- A signal step that runs inside the existing daily GitHub Actions job, after
  the price load and dbt tests pass.
- Live positions tracked with the phase 4 engine's own rules (fills, ARA/ARB,
  lots, liquidity, fees, time stop).
- `fct_signal`, a lifecycle mart: signalled → filled or not filled → exit
  signalled → closed, with net return.
- A Telegram digest to one private group; an alert instead of a digest when
  data is missing or tests fail.
- Owner setup guide (`docs/setup/telegram.md`) and study guide
  (`docs/study/phase-5a.md`).

## Non-goals

- The dashboard, live-vs-backtest charts (5b).
- Placing orders, per-user subscriptions, more than one Telegram group.
- Any change to how the backtest tunes or qualifies pairs.
- Intraday anything.

## Anti-goals

- **A signal without its track record and the disclaimer.**
- **A live record that differs from what the digest said at the time.** A
  digest, once sent, must stay true: later runs may add events to a signal
  (filled, exited) but must never make an earlier digest line disappear or
  change.
- **Fill or exit logic written a second time** outside the engine.
- **Tickers or signals in public places.** GitHub Actions logs and summaries
  show counts only (the repo may become public); signals appear only in the
  private group and the warehouse.
- **Silent failure.** A trading day that produces no digest and no alert.

## Approaches

**Tracking open positions** (owner chose A):
- **A. Replay every evening.** Rerun the engine's `simulate()` for each
  qualifying pair over all days since go-live, using the parameters and
  qualified list in force on each entry date. The only thing carried over
  between runs is an append-only log of what was announced (see "Replay,
  with sent decisions frozen"); positions are recomputed, so a missed,
  failed or repeated run cannot leave state wrong, and live tracking uses
  the backtest's rules by construction. Cost: a new append-only history of
  what was in force when; compute grows slowly but stays tiny. **Chosen.**
- B. A positions ledger updated each evening by new code. Reads like a story,
  but rewrites fill/exit rules outside the engine (two copies that can
  disagree) and needs repair logic for failed or doubled days.

**Dashboard hosting** (owner chose A, recorded here for 5b): Streamlit
Community Cloud private app with email-invited viewers, over Streamlit's own
login with an allowlist in app settings.

## Decisions

### What is in force when: `signals.snapshots`

- A new Python-owned, **append-only** table `signals.snapshots`, one row per
  backtest run × strategy × stock that may signal, holding: the run's
  `data_end` (**the snapshot key**; the backtest's run id is random per run
  and is kept only as a column), strategy, live `params_key` and the
  parameters as JSON, ticker, and **a copy of the pair's out-of-sample track
  record** (trades, win rate, mean net return). The backtest tables keep
  only the latest run, so the snapshot must carry the record the digest
  quoted *(Claude's call)*.
- **Built in Python**, not from the dbt mart: `walkforward.qualify()`
  (already tested to match the dbt `may_signal` rule) plus a read of
  `dim_company`. `may_signal` in dbt is computed after the Python write, so
  it cannot be used inside the backtest's transaction.
- **`effective_from` is the first trading day strictly after the run's
  `data_end`** *(Claude's call)*. The monthly backtest runs after the daily
  job on the same evening, so the evening's digest was built from the older
  snapshot; using the new one for that day would rewrite a sent digest.
  Since the trading calendar has no future dates, store `data_end` and apply
  the rule "a signal day *t* uses the latest snapshot with `data_end` < *t*".
- `idx backtest` appends its snapshot in the same transaction that writes
  its results. Re-running the backtest for the same `data_end` replaces that
  snapshot, **unless a digest has already been sent from it** (any sent
  digest date after that `data_end`): then the snapshot is kept, the run
  logs why, and the backtest results are still written.
- **Go-live / bootstrap:** a command `idx signals-snapshot --target …` copies
  the current backtest results into a snapshot once (the run already in
  MotherDuck, `data_end` 2026-12-07). Signals start on the first trading day
  after it. No signals are backfilled before go-live: earlier days are
  already the backtest's out-of-sample record.
- **Excluded at snapshot time:** stocks currently on the special-monitoring
  board (`dim_company.is_special_monitoring`) and delisted stocks. Parent
  spec: they never produce live signals. *(Board history is unknown, as in
  phase 4; today's board is used.)*

### Replay, with sent decisions frozen

**Why decisions are frozen** *(Claude's call, found in review)*: strategies
read adjusted prices, and Yahoo rewrites past adjusted prices after every
dividend and occasionally corrects data. A pure replay could then find a
past entry on a different day, or not at all, which would make a sent
digest untrue. So:
- **`signals.decisions`**, an **append-only** log of every entry signal and
  every exit signal a digest announced (trading date, strategy, ticker,
  snapshot, kind). Written in the same transaction as the `signals.digests`
  row, right after Telegram accepted the messages *(Claude's call: if the
  write then fails, a rerun sends a duplicate digest, which beats a logged
  digest nobody received)*.
- When replaying, **for days that already have a sent digest, the entry and
  exit flags come from the log**, not from recomputed indicators. Only days
  without a sent digest get freshly computed flags. Fills, ARA/ARB,
  lots, fees, time stops and returns are still decided by `simulate()` on
  the current data, so the engine stays the only fill logic.
- Returns are adjusted-price ratios between two dates, so a later dividend
  adjustment scales both ends equally and leaves them unchanged; a rare raw
  data correction may still move a number slightly, which is accepted.
- A test proves it: change past adjusted prices so a logged entry would no
  longer fire; the replay still has it.

For each snapshot *S* in date order, and each pair in *S*:
1. Build the strategy with *S*'s live parameters and compute flags on the
   pair's full price history (warm-up uses all history; flags on day *t* use
   data up to *t* only, as the phase 4 look-ahead tests guarantee). Then
   overwrite the flags of already-digested days with the logged decisions.
2. **Mask entry flags** to *S*'s window: signal days from *S*'s
   `effective_from` up to, not including, the next snapshot's. Exit flags
   are not masked, so a position opened under *S* exits under *S*'s exit
   rule and time stop even after a newer snapshot takes over (or drops the
   pair).
3. **One position per strategy × stock across snapshots:** also mask entry
   flags on days before the exit fill of that pair's last position from an
   earlier snapshot. Masking (not dropping trades afterwards) keeps the
   engine the only place that decides fills.
4. Run `simulate()` with no `end_idx`; a position still open at the end of
   the data is open, not closed.

The engine needs two small additions, both test-covered and both backward
compatible with phase 4 *(Claude's call)*:
- **Per-signal skip events**, not just counts: for each entry signal that
  did not become a trade, its signal date and reason (`ara_no_fill`,
  `liquidity`, `zero_lots`, `no_trade_day`).
- **Open positions reported as open**: a live mode where a position still
  open at the data end is returned with no exit (instead of being closed as
  `open_at_end`), plus a pending exit signal date if the exit rule or time
  stop fired on the last day.
- **Suspensions are not delistings** in live mode *(Claude's call)*: the
  engine's `forced_exit` (stock stops trading before the data end) applies
  only when `dim_company` marks the stock delisted. A suspended stock's
  position stays open (and its sell keeps waiting) until it trades again.

Replay output is written as `signals.positions` (one row per entry signal,
including ones that never filled), replaced in full each run in one
transaction. It is a derived table: the permanent record is
`signals.decisions` plus the price data.

### Lifecycle and `fct_signal`

dbt mart `fct_signal` (tag `signals`), one row per entry signal:
- keys: `signal_id` (stable: strategy + ticker + signal date), strategy,
  ticker, params_key, snapshot id;
- dates and prices: signal date, entry date and traded price, shares, exit
  signal date, exit date and traded price, exit reason (`signal`,
  `time_stop`, `forced_exit`);
- `status`: `signalled` (fill pending, tomorrow's open), `not_filled` (with
  reason), `open`, `exit_signalled` (sell at next open, retried on ARB),
  `closed`;
- `net_return` after fees once closed; position value in IDR;
- the pair's out-of-sample track record copied in the snapshot (trades, win
  rate, mean net return) and a liquidity label;
- days held so far.

**Liquidity** *(Claude's call)*: the engine sizes lots and checks the 5%
cap at the next morning's open, which is unknown when the digest goes out.
So the digest **estimates with day *t*'s close**: an entry whose estimate
fails the cap or rounds to zero lots is stored as `not_filled` and not
sent. A sent entry that the engine later skips at the real open shows up in
the next digest's results as "not filled (liquidity)" or "(zero lots)",
like an ARA no-fill. Every sent entry carries a **liquidity label** from
the estimated share of the 20-day average daily value traded: under 1%
"deep", 1–5% "thin".

### The digest

- **One private Telegram group**, via the Bot API `sendMessage` over HTTPS
  with `requests` (already a dependency; no Telegram library). Secrets:
  `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`, as GitHub secrets and in the
  laptop Keychain (services `idx-signal-telegram-token`,
  `idx-signal-telegram-chat`), same handling rules as the MotherDuck token:
  never printed or logged.
- **Language: English** *(Claude's call: matches the code and docs; easy to
  change later)*.
- **Sections**, for trading day *t*:
  1. **New entries** (signalled on *t*, buy at the next open): ticker,
     strategy and parameters, last close, the strategy's exit rule in words,
     the pair's out-of-sample record (trades, win rate, mean net return),
     liquidity label. Not filled the next morning? It shows up in section 3.
  2. **Exits** (exit signalled on *t* or still waiting on ARB): ticker,
     strategy, days held, return so far on the close.
  3. **Results since the last digest:** fills and non-fills (with reason)
     at today's open, and positions closed today with their net return.
  4. A footer: number of open positions, the snapshot date, and the fixed
     disclaimer: *"Strategy output based on past data. Not investment
     advice."*
- **Every trading day sends a digest**, even an empty one ("No new
  signals"), so silence means something went wrong.
- Long digests are split into several messages under Telegram's
  4,096-character limit, never mid-line.
- **Sent once per day:** a table `signals.digests` (trading date, sent at,
  message count) stops a rerun of the job from sending the same day twice;
  `idx signals --resend` re-sends the logged digest for that day (it never
  recomputes its decisions).
- **Missed days catch up** *(Claude's call)*: each run sends a digest for
  every trading day since the last sent one, oldest first, and marks older
  ones "LATE (for <date>)". An entry still says "buy at the next open", so a
  late digest that arrives after that open is marked "entry open already
  passed"; the virtual position is tracked either way, because the record
  is the strategy's, not the reader's.

### Failures and holidays

- **Freshness check before signals:** today's trading date must have IHSG
  and the latest `fct_daily_price` rows. Fetch, load and dbt test failures
  already fail `idx daily`; the signal step only runs if that step passed.
- **IDX holidays:** the trading calendar is built from data, so it cannot
  tell a holiday from a failed fetch. A seed `seeds/idx_holidays.csv` holds
  IDX's published exchange holidays for 2026 and 2027 (builder verifies
  from IDX's announcement and cites it). On a listed holiday: no digest, a
  one-line note in the Actions summary. On a weekday that is not a listed
  holiday but has no fresh data: **alert**.
- **Alert:** a short Telegram message ("Daily job failed: <reason>. Today's
  digest may be missing or incomplete. See the GitHub run.") plus the job
  failing, so GitHub's failure email fires too. *(Wording changed during
  the build: a dbt failure after a successful send would otherwise claim
  "no digest".)*
  Reasons never include secrets or stack traces.
- The alert is a **separate final step in `daily.yml`** that runs when any
  earlier step failed (`if: failure()`), with only the Telegram secrets. It
  covers every failure: fetch, load, dbt tests, freshness, and the signal
  step itself. It runs a small `idx alert --reason …` command that needs no
  warehouse access.

### Running

- CLI: `idx signals --target dev|prod [--send/--no-send] [--resend]
  [--date YYYY-MM-DD]`. On `dev`, the default is `--no-send`: the digest is
  printed to the terminal instead. `idx signals-snapshot --target …` for the
  one-off bootstrap.
- **Workflow:** a new step in `daily.yml` after "Run daily pipeline", same
  job (so the shared `motherduck-writes` concurrency group still covers it),
  with the two Telegram secrets on that step only. The Actions summary shows
  counts only (new entries, exits, open positions), never tickers.
- dbt: every existing build (`pipeline.py` transform op, `idx transform`,
  `idx cloud-bootstrap`) adds `--exclude tag:signals` next to the existing
  `--exclude tag:backtest`. `fct_signal` is built only by the signal step,
  after it writes `signals.positions` (`dbt build --select tag:signals`).

### Testing

- Replay fixtures by hand: entry masking to the snapshot window; a position
  opened under snapshot 1 exits under snapshot 1's rule after snapshot 2
  changes parameters; a pair dropped by snapshot 2 still exits; no
  overlapping positions across snapshots; `effective_from` strictly after
  `data_end`.
- **"A sent digest stays true":** replay on data cut at day *t*, then on
  data to *t+5*; every row from the first run is still there with the same
  signal date, ticker and strategy, and only gains later events. Repeat
  with past adjusted prices altered between the two runs: logged decisions
  survive.
- Suspended (not delisted) stock: position stays open; delisted: forced
  exit. Snapshot keyed by `data_end`; replacing a used snapshot is refused.
  Catch-up of two missed days sends two digests in order, the older marked
  late.
- Determinism: two replays on the same data give identical tables.
- Engine additions: skip events match the existing skip counts; live mode
  leaves the last position open; phase 4 results unchanged (existing tests).
- Digest: section contents, empty-day message, splitting at 4,096
  characters, disclaimer always present, send-once guard, holiday and
  missing-data paths, Telegram call mocked (`responses`), no token in any
  log output.
- CI runs an end-to-end `idx signals --target dev --no-send` on the sample
  data.

## Owner actions (cannot be done by Claude)

- Create a bot with @BotFather, create the private group, add the bot, and
  get the group's chat id (the setup guide walks through it).
- Store the token and chat id in Keychain and as GitHub secrets, the same
  hidden-input way as the MotherDuck token.

## Left to the builder

- Module layout (suggest `src/idx_signal/signals/` with `snapshot.py`,
  `replay.py`, `store.py`, `digest.py`, `telegram.py`).
- Exact column names beyond those above; message formatting details.
- How the exit rule is put into words per strategy (one short sentence each,
  kept next to the strategy class).
- Performance, as long as the signal step adds under 5 minutes to the daily
  job.
