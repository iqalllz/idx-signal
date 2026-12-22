# Phase 5a study guide: daily signals and the Telegram digest

Written for you, the owner, to read before an interview. Jargon is explained
the first time it appears. Everything here was checked against the code as of
the Phase 5a commits; the file names tell you where to look. Only totals and
aggregate counts appear here, never per-stock results or signals: the repo may
go public, and signals live only in the private group and the warehouse.

## What we built

Phase 4 found which strategy x stock pairs "earned the right to signal" (the
flag `may_signal`). Phase 5a uses that list every trading evening: it checks
which of those pairs fired today, tracks each signal as a **virtual position**
until it exits, records what it really returned, and sends a summary to a
private Telegram group. The sentence to be able to say: "live signals and live
results come from exactly the code that was backtested."

- **A snapshot** (`signals/snapshot.py`, `signals/store.py`): a frozen copy of
  "which pairs may signal, with which parameters and which track record", one
  per backtest run.
- **A replay** (`signals/replay.py`): every evening, rerun the phase 4 engine
  over all days since go-live for every pair in the snapshots, and read the
  positions off the result.
- **A decision log** (`signals.decisions`): what each sent digest announced,
  frozen, so a sent digest never changes.
- **The digest** (`signals/digest.py`) and **the Telegram client**
  (`signals/telegram.py`): text building, splitting, sending.
- **The run** (`signals/run.py`, CLI `idx signals`): the evening orchestration,
  with catch-up for missed days.
- **A calendar check** (`signals/calendar.py`, `seeds/idx_holidays.csv`):
  holiday or failure?
- **A mart**, `fct_signal` (`transform/models/signals/`), and **a workflow
  step plus an alert** in `.github/workflows/daily.yml`.
- **Two small engine additions** (`backtest/engine.py`): live mode and skip
  events.

The data flow on a trading evening:

```
backtest.* (phase 4) --idx signals-snapshot (once; backtest also appends one)--> signals.snapshots
                                                                                   |
 marts.fct_daily_price --> prices   signals.decisions (what was announced) --------+
                                |                |                                |
                                v                v                                v
                         replay(): per snapshot, per pair -> strategy flags (frozen on digested days)
                                               -> engine.simulate(live=True) -> positions
                                                       |
                       pending day d: build_digest --> Telegram --> (only then) log digest + decisions
                                                       |
                  final replay on all data -> signals.positions --dbt--> marts.fct_signal
                                                       |
                     any failure in the job -> `idx alert` -> Telegram "Daily job failed: ..."
```

What it cannot do: it places no orders, has no dashboard (that is 5b, which
only reads the tables written here), uses end-of-day data only, and shows one
group the same digest.

## What the first real runs showed

The controller (the process that supervised the build) ran the whole thing on
a copy of the real data: the snapshot moved back in time and "today" set ten
trading days later, no sending. A 10-day catch-up on real data produced 10
digests (9 of them marked LATE) with 77 entries in total, 71 positions open
and 6 entries still waiting to fill, and the dbt step passed (4 models and
tests). It took about 3.5 minutes of wall time. Those are the only live-style
numbers in this guide; nothing here says whether the signals make money. That
needs months of live record, and the Phase 4 result stands: almost nothing
beats luck.

## Walk the code

### The two engine additions (`backtest/engine.py`)

Phase 4's `simulate()` assumes data that ends at a clean point. Live data just
stops at today. Two backward-compatible additions (the phase 4 tests still
pass unchanged):

- **Live mode** (`live=True`): a position with no exit fill by the last row is
  returned **unfinished** (`exit_reason` `open`, or `exit_pending` if the sell
  was already decided and fills at the next open) instead of being closed at
  the last close as `open_at_end`. A pending trade also says why it will be
  sold (`pending_reason`: `signal` or `time_stop`); the replay needs that for
  the decisions log (below). Phase 4 trades leave it `None`, and
  `backtest.trades` does not store it (its columns are listed in
  `backtest/store.py`).
- **Skip events** (`events=[...]`, `SkipEvent`): for every entry signal that
  did not become a trade, its date and reason (`ara_no_fill`, `liquidity`,
  `zero_lots`, `no_trade_day`, or `pending` for one too fresh to fill). Phase
  4 only kept counts; a live digest must say which signal failed.
- `size_position` is a standalone function, so the replay reuses the exact lot
  and liquidity maths for its pre-send estimate.

Why here and not in new code: the anti-goal is "fill or exit logic written a
second time". Every fill, exit, fee and return still comes from `simulate()`.

### `calendar.py` and `seeds/idx_holidays.csv`

The trading calendar is built from data (IHSG dates), so on its own it cannot
tell "IDX was closed" from "the fetch failed". `check_freshness` first asks
which trading day the run must cover, then classifies the data as `fresh`,
`weekend`, `holiday` or `stale`:

- **The evening.** `config.last_evening_jakarta()` gives the last day whose
  17:00 has passed. GitHub can start the run many hours late, so a run at
  05:00 on the 9th still works for the evening of the 8th.
- **The trading day.** `last_trading_day` steps back from that evening over
  weekends and listed holidays. Saturday evening must cover Friday.
- `stale`: that trading day has no prices. The run fails and the alert fires,
  but only once the prices are overdue (next point).
- **Not in yet.** GitHub often starts the evening run between midnight and
  05:00, while Yahoo is still finishing the day: in December 2026 the day was
  missing at 03:16, and at 04:24 its stocks had no closing price yet. Both are
  normal, so a stale run with the real clock returns `waiting` and exits 0
  until `prices_due`: 07:00 the morning after the oldest missing trading day.
  A later run sends the digest. From 07:00 a missing day is a real failure.
  The daily step does its part: a day on which some stock has no close is
  held back instead of loaded (`waiting_day` in its summary), so the data
  check no longer fails on Yahoo's half-finished rows.
- `weekend` / `holiday`: the evening itself had no trading, and the day before
  it did arrive. The run is quiet only if no digest is waiting.

That is the rule "silence means something went wrong": if the group hears
nothing about a trading day, a failure already pinged it.

**Where the holiday dates come from (say this honestly).** `idx.co.id` blocks
automated fetches, so the dates could not be read from IDX itself. They come
from news outlets reporting IDX's announcements: 2026 from Peng-00171/BEI.POP/09-2025,
2027 from Peng-00169/BEI.POP/09-2026, each date found in at least two
outlets, with the URLs in the seed's header comments. So **2026 and 2027 are
secondary-sourced**. The 2026 list was also verified against actual IHSG
trading days (no listed holiday traded, and the 29 May 2026 day that looks like
a holiday did trade). The 2027 list could not be checked that way yet. A
wrong or missing date costs one false alert (a missing holiday) or one
missed alert (a wrong extra holiday).

### `snapshot.py` and `store.py` (what was in force when)

`build_snapshot` takes the backtest trades, the fold parameters and the
company table and returns one row per pair that **may signal**: it reuses
`walkforward.qualify()` (already tested against the dbt rule), keeps pairs
that qualify and whose strategy is positive overall, attaches the strategy's
**live** parameters (the "live" fold, tuned on all data), copies the pair's
out-of-sample record (trades, win rate, mean net return), and drops stocks
that are delisted or on the special-monitoring board (today's board; history
unknown, as in phase 4).

Why a snapshot at all? The backtest tables keep only the latest run. If the
digest quoted "64% win rate over 20 trades" tonight, a later backtest must
not rewrite what that digest said. So each run's result is copied, keyed by
the run's `data_end` (the last price day it used).

**The key rule: "signal day t uses the latest snapshot with `data_end` < t".**
The monthly backtest is scheduled at 13:00 UTC, after that day's digest job at
11:17 UTC. Its `data_end` is that same day, so it must not apply to that day's
digest (already sent from the older snapshot). Strictly-less-than makes the new
snapshot start the next trading day. There are no future dates in the calendar
to compute an "effective from" date from, so we store `data_end` and apply the
rule when reading.

`write_snapshot` replaces a snapshot with the same `data_end` (a re-run on the
same data) **unless a digest dated after that `data_end` exists**: then it
writes nothing and says why, and the backtest's own results are still
written. The same refusal covers a *new* `data_end` older than a sent digest:
that snapshot would own days the digest already covered. The backtest writes
its snapshot in the same transaction as its results (a `before_commit` hook
in `backtest/store.py`).

Each write also adds one row to `signals.snapshot_runs` (data_end, run id,
time, number of pairs), **even when no pair qualified**. The replay takes
its windows from these runs, not from the snapshot rows: an empty newer
snapshot has no rows, yet it must still end the older snapshot's window
(otherwise the older list would keep opening positions forever). Positions
the older snapshot already opened still exit under its rule. For snapshots
written before this table existed, `read_snapshot_runs` falls back to the
`data_end`s found in the snapshot rows.

`idx signals-snapshot` is the one-off bootstrap (and a repair tool): it builds
a snapshot from the backtest already stored. With `--replace-unused` it first
deletes every older snapshot, in the same transaction, and only while no
digest exists: the first run catches up every trading day after the oldest
snapshot, so an old bootstrap would mean a long series of LATE digests. Signals are not backfilled before
go-live: earlier days are already the backtest's out-of-sample record.

Tables in the `signals` schema: `snapshots` and `snapshot_runs`
(append-only), `decisions` (append-only), `digests` (one row per digest, with
its text, for `--resend`), and `positions` (derived, replaced in full each
run).

### `replay.py` (recompute, but freeze what was said)

**Replay vs ledger.** Two ways to track open positions:

- A **ledger**: keep a table of open positions, update it each evening with new
  code ("did anything exit?"). Reads like a story, but it is a second copy of
  the fill and exit rules, and a missed or doubled evening leaves it wrong
  with repair code needed.
- A **replay** (chosen): each evening, rerun the backtest engine from go-live
  over all the data and read the positions off the result. State is
  recomputed, so a missed, failed or repeated run cannot corrupt anything, and
  the live record is by construction the backtest's logic. The cost: a bit
  more compute (tiny here) and a need to freeze what was announced (next).

**Frozen decisions, and why.** The strategies read **adjusted** prices, and
Yahoo rewrites past adjusted prices after every dividend and sometimes
corrects data. A pure replay could find a past entry on a different day, or
not at all, so a sent digest ("buy X at tomorrow's open") would become untrue.
So `signals.decisions` logs every entry and every rule exit a digest
announced, written in the same step as the digest row. When replaying, **for days that
already have a sent digest, the flags come from the log**, not from
recomputed indicators; only undigested days get fresh flags. Fills, ARA/ARB,
lots, fees, time stops and returns are still decided by `simulate()` on the
current data. Returns are ratios of adjusted prices between two dates, so a
later dividend scales both ends equally and leaves the return unchanged. A
test changes past adjusted prices so a logged entry would no longer fire and
checks the replay still has it.

**Why time stops are not logged.** A time stop is "sell N rows after the
buy": it counts rows, so a rewrite of adjusted prices cannot move it, and the
engine re-derives it identically every evening. Logging it would even do
harm: on a digested day the logged exit flag goes to the engine as an exit
*signal*, and the engine checks exit signals before the time stop, so the
position would come back on the next replay as `exit_reason = signal`
instead of `time_stop` (same dates, wrong label). So the digest announces a
time stop ("sell at next open (time stop)") but logs only rule exits; a test
digests every day of a time-stop exit and checks the label survives. The run
counts logged entries with no replay
row ("vanished"); it should always be 0 and the summary line warns if not.

How one pair is replayed (`_replay_pair`), for each snapshot oldest first:

1. Compute the strategy's flags with that snapshot's parameters on the full
   history (flags on day t only use data up to t, the phase 4 look-ahead test
   guarantees it), then overwrite digested days with the log.
2. **Mask entries to the snapshot's window** (from its first signal day up to
   the next snapshot run's, empty or not). **Exits are not masked**: a position exits under the
   rule and time stop of the snapshot that opened it, even after a newer
   snapshot changed the parameters or dropped the pair.
3. **One position per pair across snapshots**: also mask entries before the
   previous position's exit. Masking (not deleting trades afterwards) keeps
   the engine the only place that decides fills.
4. Run `simulate(live=True)`; delisted stocks are force-closed, suspended ones
   stay open.

**Liquidity: estimate at the close, real fill at the open.** The engine sizes
the lots and checks the 5% liquidity cap at the *next morning's open*, which
nobody knows when the digest goes out in the evening. So the digest estimates
with day t's close: if the estimate fails the cap or rounds to zero lots, the
entry is stored as `not_filled` (`liquidity_estimate` / `zero_lots_estimate`)
and **not sent**. Every sent entry carries a label from the estimated share of
the 20-day average daily value traded: under 1% "deep", 1 to 5% "thin". If the
real open then fails the check, the engine records the real reason, and the
next digest's results section says "not filled (too illiquid at the open)".
Alternative: use the next open and send the digest in the morning; rejected
because the evening digest is the product.

`signal_id` is stable: strategy + ticker + signal date. `status` is
`signalled` (fill pending), `not_filled`, `open`, `exit_signalled` (sell at
the next open, retried on ARB), or `closed`.

### `digest.py` (text only)

`build_digest` turns the positions frame into one digest: **new entries**
(last close, the strategy's exit rule in words, the pair's track record,
liquidity label), **exits** (exit rule or time stop, days held, return so
far), **results since the last digest** (fills, non-fills with a reason,
closures with net return), and a footer (open positions, snapshot date, the fixed disclaimer: "Strategy
output based on past data. Not investment advice."). Every trading day sends
one, even "No new signals", so silence means failure. Dynamic text goes
through `html.escape` (Telegram HTML mode). `split_messages` cuts at line
boundaries under Telegram's 4,096-character limit; a single line longer than
that is a bug and fails the run (and so alerts) on purpose. Estimate rows
(the not-sent ones) are never shown.

### `telegram.py` (the Bot API, and not leaking the token)

Plain `requests`, no Telegram library: one POST per message to `sendMessage`.
On HTTP 429 it waits what Telegram asks (at most 30 s) and retries once;
anything else raises `TelegramError`. The security point: the bot token is part
of the request URL, and `requests` puts the URL in its exception messages. So
the `except` block keeps only the exception's **class name** and the error is
raised outside it, so Python does not attach the original as `__context__`
either. A test checks that no token appears in any error or log output.

### `run.py` (the evening, with catch-up)

`run_signals` reads everything, closes the connection (sending can be slow),
then:

1. Freshness check (above): stale fails once overdue and waits before that; a
   weekend or holiday with nothing pending returns quietly. The Telegram secrets are read only when a digest
   is actually sent, so a quiet day never fails for want of them.
2. **Pending days**: trading days after the first snapshot run's `data_end` and
   after the last sent digest. Normally just the newest one. After a missed
   evening, every day since, oldest first.
3. For each pending day d: replay "as of d" (prices cut at d, snapshots with
   `data_end` < d), build the digest, send it, and only then log it. A stock
   `dim_company` calls delisted today counts as delisted in that replay only
   if it had already stopped trading by d; otherwise its position would be
   force-closed at d's close, an exit that never happened.
4. A final replay on all data replaces `signals.positions`, then `dbt build
   --select tag:signals` builds `fct_signal`.

**Catch-up and LATE.** A digest for a day older than the newest trading day
is headed "LATE (for <date>)", and its entries say the next open has already
passed (you could not have bought at it). The newest trading day is never
LATE, even when GitHub starts its run the next morning. If that run starts after
09:00 on the next trading day (`next_open_passed`), its entries carry the same
"entry open already passed" line, because the market has opened by then. The
virtual position is tracked either way, because the record is the strategy's, not the reader's.

**Send-then-log trade-off.** If sending succeeds and the log write then fails,
the next run sends that day again: a duplicate. The other order could log a
digest nobody received, and it would never be sent. A duplicate is the
failure we can see and live with. A crash between the two is the case
`signals.digests` cannot protect against, and the troubleshooting list says
so. Sent-once is otherwise enforced by `digests` (a rerun sends nothing).

`--resend` sends the stored text of a day again, re-splitting it; it
recomputes nothing and logs nothing.

**Public output is counts only.** The summary line ("Signals: 1 digest sent,
N new entries, ...") goes to the Actions log and summary; the repo may become
public. Unexpected errors print only their class name, because a database or
HTTP error text can carry tickers or secrets.

### The workflow and the alert (`.github/workflows/daily.yml`)

A new step "Send signals" after the pipeline step, in the same job (so the
`motherduck-writes` concurrency group still covers it). It runs only if the
pipeline step passed, so a digest is never built from half-updated data. It is
the only step that has both the MotherDuck token and the Telegram secrets.

The **alert** step runs `if: failure() || cancelled()`, has only the Telegram
secrets, and runs `idx alert --reason ...`. `cancelled()` matters because a
job that hits its 45-minute timeout is *cancelled*, not failed; without it a
timeout would pass in silence. The reason is picked from the step outcomes
(passed through `env`, compared as fixed strings, never pasted into the
script): "price update or data checks", "signal step", "job timed out or was
cancelled" or "setup". A test runs that script with a fake `uv` for each
combination of outcomes. It needs no
warehouse access, and always exits 0 so a Telegram outage cannot hide the real
failure; the job still fails and GitHub emails you too. The text says "Today's
digest may be missing or incomplete" rather than "no digest": the failing step
can be the dbt build after the digest was already sent, and "no digest" would
be a lie.

All dbt builds (`idx daily`, `idx transform`, `idx cloud-bootstrap`) now add
`--exclude tag:signals`, as they do for `tag:backtest`: `fct_signal` needs
`signals.positions`, which only the signal step writes.

### `fct_signal` (`transform/models/signals/`)

One row per entry signal. It adds only what a reader wants next to the
replay's numbers: company name and board, rupiah position size, last close, and
`return_to_date` (the engine's net return when closed; for open positions a
gross adjusted-price ratio with fees not yet deducted) and `days_held`. It
decides nothing about fills.

## Why each choice, and the alternatives

| Choice | Alternative | Why this one |
|---|---|---|
| Replay the engine every evening | Positions ledger updated by new code | One copy of fill logic; self-healing after missed runs |
| Frozen decisions for digested days | Pure replay | Yahoo rewrites adjusted history; a sent digest must stay true |
| Signal day t uses snapshot with `data_end` < t | Use the newest run | The monthly backtest runs after the digest; no rewriting a sent day |
| Estimate liquidity at the close | Wait for the open | The evening digest is the product; the open is unknown |
| Send, then log | Log, then send | Duplicate beats a logged digest nobody got |
| Digest every trading day | Digest only on signals | Silence must mean failure |
| Alert as its own `if: failure() \|\| cancelled()` step | Alert from inside the failing code | Covers every failure, including a crash before our code runs |
| Plain `requests` | A Telegram library | One endpoint; no extra dependency; full control of what an error shows |
| Python-built snapshot | dbt `may_signal` mart | `may_signal` is computed after the backtest's write; it cannot be read inside that transaction |

## Known limitations (say these before the interviewer does)

- **Not-sent estimate rows disappear once their day is digested.** An entry
  whose close-time estimate failed shows up as `not_filled` before its day is
  digested, as information. After the digest it is gone, because digested days
  take their flags only from the log, and it was never sent. Nothing sent is
  ever lost.
- **Suspensions use today's board and delisting status.** The delisted set and
  the special-monitoring board are today's, as in phase 4. A suspended stock
  keeps its position open (and a pending sell waiting) until it trades
  again; it is force-closed only if `dim_company` marks it delisted.
- **Holiday dates are secondary-sourced** (2026 and 2027), as above. 2027 is
  not yet checked against trading data. The list needs a yearly refresh.
- **A real-money reader sees different fills.** The record is the strategy's:
  fills at the next open with the engine's rules, a fixed IDR 10 million
  position, no slippage beyond the rules. A LATE digest can arrive after the
  open it refers to.
- **A rare raw data correction can still move a number** slightly; only
  adjusted-price rewrites are neutralised.
- **Secrets and URL logging.** The token is in every Telegram request URL.
  urllib3 at DEBUG log level would print it, so the workflow never enables
  DEBUG; the code never logs URLs; errors keep only class names.
- **Survivorship bias and the phase 4 limits** carry over: the pairs that may
  signal were chosen from a biased, four-year backtest.
- **Not investment advice**, and the digest says so.

## Try it

Preview without sending (needs the dev warehouse with a backtest, then a
snapshot):

```bash
uv run idx backtest --target dev          # about 3 minutes, no network
uv run idx signals-snapshot --target dev
uv run idx signals --target dev           # prints the digest(s); sends nothing
```

Read `tests/test_signals_replay.py` for hand-built fixtures (window masking, a
pair dropped by a newer snapshot still exiting, no overlapping positions) and
the "a sent digest stays true" test. Then query the result:

```sql
-- how many signals are in each state
select status, count(*) from marts.fct_signal group by 1 order by 1;

-- what each digest announced, counts only
select trading_date, kind, count(*) from signals.decisions group by 1, 2 order by 1, 2;
```

## Interview questions

**1. Why replay every evening instead of keeping a table of open positions?**
A table needs new code that re-implements fills and exits, and a missed or
doubled evening leaves it wrong. Replaying the backtest engine over all days
since go-live recomputes everything from data, so a failed or repeated run
cannot corrupt state, and the live record uses the backtest's own code. The
cost is compute, which is tiny here, and the need to freeze what was announced.

**2. If you recompute, how can a sent digest stay true?**
Entry and exit flags of days with a sent digest come from an append-only log of
what the digest announced, not from recomputed indicators. Yahoo rewrites
adjusted prices after dividends, so recomputed flags could differ. Fills and
returns are still computed by the engine. Time stops are the exception: they
count rows, which no price rewrite can move, so the engine re-derives them and
they are not logged. A test alters past prices and checks a logged entry
survives, and the run counts any logged entry that vanished.

**3. Why does a signal on day t use the snapshot with `data_end` < t?**
The monthly backtest runs after the daily digest on the same evening and its
`data_end` is that day. If that day's digest could use it, the digest would be
rebuilt from a list that did not exist when it was sent. Strictly less than
makes a new snapshot take effect the next trading day.

**4. Why estimate liquidity at the close when the engine checks at the open?**
The digest goes out in the evening; the next open is unknown. We estimate with
the close and do not send entries that fail it. If the real open fails the real
check, the next digest reports the non-fill and its reason. We never hide a
sent entry's outcome.

**5. Why send first and log second?**
Two operations cannot be made atomic across Telegram and the database. If
the send succeeds and the log fails, the next run duplicates a digest, which is
visible and harmless. The reverse order could record a digest nobody received
and never resend it.

**6. How do you tell a holiday from a failed data fetch?**
The calendar is built from price dates, so it cannot. A seed of IDX holidays
for 2026 and 2027 settles it: take the last evening that has passed, step back
over weekends and listed holidays, and that day must have prices. If not, it is
a failure and an alert. Using "the last evening" instead of today's date keeps
this right when GitHub starts the job after midnight. The seed's dates come
from news reports of IDX's announcements (IDX blocks automated access), cross-checked in at least two outlets, and the
2026 list was verified against real trading days.

**7. What happens when the evening run is missed?**
The next run finds every trading day since the last sent digest and sends them
oldest first, each replayed as of its own day, the older ones headed "LATE".
Entries in a late digest say the open has passed. A smoke test of a 10-day
catch-up on real data produced 10 digests and 77 entries.

**8. How do you keep the bot token out of logs?**
It lives in the request URL, which `requests` includes in exception text. The
client keeps only the exception's class name and raises outside the `except`
block so no `__context__` carries the original. Public output is counts only,
the workflow never enables DEBUG logging (urllib3 would print the URL), and
the token is stored through a hidden prompt into the Keychain and piped to
`gh secret set`, never on a command line.

**9. Why a separate alert step and not an alert inside the signal code?**
Failures can happen before our code runs (install, fetch, dbt). A step with
`if: failure() || cancelled()` covers all of them, timeouts included, and it needs only the Telegram secrets, not
the warehouse token. It always exits 0 so a Telegram outage cannot mask the
original failure, and its wording says the digest "may be missing or
incomplete" because the failing step can come after the send.

**10. Does this show the signals make money?**
No. The phase 4 backtest found almost nothing beats luck, and the pairs that
may signal come from a survivorship-biased four-year window. The live record
is the first out-of-sample evidence there is, and it needs months to mean
anything. The digest carries each pair's track record and a disclaimer for
that reason.
