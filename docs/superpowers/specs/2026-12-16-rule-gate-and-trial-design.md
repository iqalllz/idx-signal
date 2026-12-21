# Rule gate, two new rules and a silent trial

Date: 2026-12-16. Builds on `2026-12-08-phase-4-backtest-design.md` and
`2026-12-08-phase-5a-signals-design.md`; where this document is silent, those
rule. Status: approved by the owner on 2026-12-17; the luck test in the gate was
changed with the owner's approval on 2026-12-21 (see "The gate").

## Intent

The owner asked how to improve the backtest method and the win rate. The
evidence says the main problem is not the exit or the parameters but **which
rules may signal**: the weakest rule sends almost every signal, and the
strongest can never send one. This design judges whole rules instead of single
stocks, adds two filtered rules, and tries the result live **without sending
it**, so the Telegram digest changes only after real evidence.

## What is wrong today

A strategy x stock pair may signal with at least 15 out-of-sample trades and a
mean net return above zero, if its strategy is positive overall.

- 206 of the 211 pairs that qualify are `volume_spike`, whose mean trade made
  money in 1 of 4 test years. The mean trade of `rsi_reversion` made money in all
  4, but it trades each stock too rarely to have reached 15.
- **The pair test selects nothing.** Applied with only the data known at the
  end of 2025, it picks pairs that won 34.0% of their 2026 trades with a mean
  of -5.6%. All `volume_spike` trades in 2026: 29.9% and -5.6%. (IHSG fell
  about 41% in 2026, so most long trades lost.)

## Evidence for this design

The new rules were run through the real walk-forward engine in a throwaway
script (data to 2026-12-15, nothing saved). "Day mean" averages the trades of
each signal day first, then the days: it is what someone gets who splits the
same money over each day's signals.

| Rule | Trades | Win rate | Mean net | Day mean | Years positive* | Beats random** |
|---|---|---|---|---|---|---|
| `rsi_weak_market` (new) | 674 | 59.9% | +5.7% | +2.1% | 4 of 4 | yes |
| `rsi_reversion` | 945 | 57.0% | +3.7% | +0.4% | 2 of 4 | no |
| `donchian` | 4,690 | 41.4% | +3.1% | +2.0% | 2 of 4 | yes |
| `volume_spike_calm` (new) | 9,108 | 41.5% | +2.0% | +1.0% | 2 of 4 | no |
| `ma_cross` | 3,008 | 39.8% | +1.8% | +2.0% | 2 of 4 | yes |
| `bollinger` | 3,480 | 54.0% | +0.8% | -0.4% | 2 of 4 | no |
| `volume_spike` | 12,332 | 38.9% | +0.6% | -0.2% | 1 of 4 | no |

\* Both the mean and the day mean above zero in that year.
\** Both the mean and the day mean above all 20 random-date repeats, the test
planned at first.

What this does **not** show:

- **`rsi_weak_market` is promising, not proven.** Its 10 busiest days hold 37%
  of its trades (55 on one day); without them it won 53.9% with a mean of
  +3.6%. Resampling whole months gives a 95% range for the day mean of -1.6%
  to +6.2%, which includes zero.
- **The filters and the gate were chosen after seeing 2023-2026.** About 40
  filter and rule combinations were looked at. Walk-forward protects the
  parameters, not our choice of rules. Only new data can, hence the trial.
- **Survivorship flatters this kind of rule most.** Some delisted stocks have no
  prices on Yahoo (31 in the last run), and a rule that buys sharp falls would
  probably have bought some of them.
- The 2023 fold of `rsi_weak_market` tunes on only 63 trades: the 200-day
  average first exists on 2022-09-27.

## Goals

- One rule-level gate, computed on every backtest run and shown with its reasons.
- Two new rules, in the backtest next to the old ones under the same engine.
- A live trial record, frozen day by day like the real one, that never reaches
  Telegram.
- Promotion criteria written down before the first trial signal.

## Non-goals

- Any change to the digest, the live pairs or open positions. `volume_spike`
  keeps sending until the owner decides otherwise.
- Portfolio simulation, a cap on signals per day, the per-signal warning and the
  result against IHSG for each live position. Each gets its own design.
- Stop-losses and profit targets. Tested on past trades: an 8% stop lowered the
  win rate; selling `volume_spike` at +10% raised its 2025-26 win rate from 41%
  to 49% and cut the mean from +2.2% to +0.7%.

## Anti-goals

- A trial rule reaching the digest, or being shown as "may signal".
- Trial trouble delaying or blocking the digest.
- Loosening the gate or the promotion criteria after seeing trial results.
- Trial signals backfilled into the past. Those days are already the backtest.

## Approaches

**How to add the filters**

- **A. New rules next to the old ones. Picked:** old and new are compared in the
  same run, and live signals and open positions are untouched.
- B. Change the old rules. Less code, but the live digest would change at once.
- C. Make the filters tunable parameters. Doubles the combinations tried, and so
  the room for luck.

**What the gate measures**

- **A. Mean and day mean, both. Picked:** nobody can buy 55 stocks in one
  evening, so a rule must also work when every signal day counts the same.
- B. Mean only. `bollinger` would pass, although an equal stake per signal day
  lost money.
- C. Day mean only. `ma_cross` would pass, although its trades lost money on
  average in 2 of 4 years.

**How to try it live**

- **A. A silent trial in its own tables. Picked:** the live record is never
  touched.
- B. A `trial` column in the live tables. Less code, but every live query must
  remember the filter, and one that forgets sends a trial signal.
- C. Switch the digest now. Fastest, on evidence that is not strong enough.

## Decisions

### The two rules

- **`rsi_weak_market`**: the entries of `rsi_reversion` on days when IHSG closed
  **below its 200-day average**. Same grid, exits and time stop.
- **`volume_spike_calm`**: the entries of `volume_spike`, except on days when the
  stock's adjusted close rose **more than 10%**. Exactly 10% is allowed. Same
  grid, exits and time stop. It fails the gate today, but costs nothing to keep
  in the backtest, where each monthly run judges it again.
- Each subclasses its parent and only removes entries.
- The 200 days and the 10% are fixed constants, not grid parameters.

### The market flag

- `load_prices` adds one boolean column, `market_weak`, to every stock frame.
  The backtest, the replay and the trial all read prices there, so they cannot
  disagree.
- It uses IHSG closes up to and including that day. A missing IHSG close (the
  newest can be NULL for a while) takes the last known one.
- False until 200 closes exist: unknown means no entry.
- A frame without the column is an error, never "not weak".

### The gate

A rule passes when all of these hold, on closed out-of-sample trades:

1. At least 3 of the last 4 test years are **positive**: mean and day mean both
   above zero. A year counts with at least 30 closed trades; the running year
   counts too.
2. Mean and day mean over all years are both above zero.
3. Both are above what **99% of 1,000 random-date runs** reach.

**Changed on 2026-12-21, after a rule had failed.** Condition 3 first said "above
the highest of 20 repeats". During the build, a harmless change in the order of the
random draws turned `rsi_weak_market` from pass to fail with identical trades: the
best of 20 is itself a matter of luck. Measured on 2,000 runs, 0.55% reach the
rule's day mean, and a set of 20 would fail it about one time in ten. 1,000 runs
and a fixed 99% are steadier (about one time in 40) and stricter on average. The
rule passes narrowly: day mean +2.26% against a bar of +2.14%. The change was
made knowing which rule it helps, so it is one more reason for the trial.

The runs are made only for a rule that meets 1 and 2, because they take minutes for
a rule that trades a lot. Each rule has its own random numbers, so adding a rule
cannot change another one's verdict. Result: a new table `backtest.rule_gate`, one row per
rule, with every number above, `passes`, and the first failed condition in
words. It is computed in Python only, because the random part cannot be done in
SQL. With today's data only `rsi_weak_market` passes.

### Keeping trial rules out of live

- Strategy classes get `on_trial` (default `False`; `True` for the two new ones).
- `build_snapshot` drops rules with `on_trial`, and `may_signal` in
  `fct_strategy_performance` is false for them (joined from `rule_gate`).
- A test builds the live snapshot with and without the new rules and expects
  identical rows.

### The trial

- **Who:** every rule that passes the gate, old or new, on every stock except
  delisted and special-monitoring ones. The 15-trades-per-stock test is not used.
  The liquidity estimate applies as it does live.
- **Record shown:** the whole rule's, since most stocks have only one or two
  trades.
- **How:** the existing `replay()`, unchanged, on separate tables:
  `signals.trial_snapshots`, `trial_snapshot_runs`, `trial_decisions`,
  `trial_days` and `trial_positions`. Decisions freeze when a day is logged, for
  the same reason as live: adjusted prices get rewritten.
- `idx backtest` writes the trial snapshot in the same transaction as the live
  one. A rule that stops passing opens nothing new; its open positions finish.
- The first trial day is the first trading day after the first trial snapshot.
  Missed days are caught up, oldest first.
- **Command:** `idx trial --target dev|prod`. Prints counts only, never tickers.
- **Workflow:** a step in `daily.yml` after "Send signals". If it fails, the
  digest is already out; the job fails and the alert says "trial tracking
  (tonight's digest was sent)". Target: under 3 extra minutes.
- **Mart:** `fct_trial_signal`, the same columns as `fct_signal`, from one shared
  macro so they cannot drift apart.

### Where the owner sees it

- **Strategies page:** each rule says whether it passes the gate, and if not,
  which condition failed.
- **Live page:** a block "Rules on trial, not sent": signals, held, closed, win
  rate, mean and day mean, next to the live rules since the trial began, and
  IHSG over the same holding days. "Too early" until 20 trades have closed.
- `rules.py` gets the names and sentences for both rules: "Oversold bounce, weak
  market" and "Volume spike, calm day".
- `idx backtest-report` gets the gate table.

### Promotion, fixed now

A trial rule may be **proposed** for the digest when all of these hold:

- at least 40 closed trial trades, from at least 15 signal days in at least 3
  calendar months;
- mean and day mean above zero;
- mean above IHSG's over the same holding days;
- it still passes the gate on the latest backtest.

Then the owner decides. Promotion needs its own short design, which must settle
a cap on entries per day and what happens to `volume_spike`. These numbers limit
obvious luck; 15 signal days cannot prove an edge.

## What to expect

`rsi_weak_market` is silent while IHSG is above its 200-day average, and fired on
217 days in about four years. It comes in bursts, and long quiet stretches are
normal. If it replaced `volume_spike`, most evenings would have no new signal.

## Testing

- Both rules: entries are a subset of the parent's, exits equal, the 10% and
  200-day edges, and the existing look-ahead test (it runs over the registry).
- Market flag: no look-ahead, NULL close, the first 199 days, missing column.
- Gate: hand-made trades that fail each condition alone; one busy day that lifts
  the mean but not the day mean; a year with 29 trades does not count.
- The old five rules give the same trades as before.
- Trial: a logged day stays true after prices are rewritten; a rerun changes
  nothing; a failing trial leaves the live tables and digest untouched; nothing
  in the trial path can call Telegram.
- Public output has no tickers.

## Order of work

1. Market flag and the two rules.
2. Gate, its table and the report.
3. Trial tables, command, mart and workflow step.
4. Dashboard and study notes (`docs/study/`).

Nothing starts on production until the next `idx backtest` run there after the
merge.

## Left to the builder

Module layout, exact column names, and how the trial shares the catch-up loop
with `run_signals`.
