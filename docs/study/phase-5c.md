# Phase 5c study guide: judging a rule, and trying it without sending it

Written for you, the owner, to read before an interview. Checked against the code
on 17 Dec 2026, with numbers from the backtest on data up to 4 Dec 2026 (the two
side checks, on picks made at the end of 2025 and on the 95% range, used data up to
15 Dec). Only aggregate numbers appear here, never stocks or signals.

## What we built

You asked: how can the backtest and the win rate get better? The answer was not a
better exit or finer settings. It was that **the wrong rule was allowed to speak**.

The sentence to be able to say: "I found that my own selection test picked noise,
replaced it with a test of the whole rule, and now try the winner on live data in
silence before anyone may act on it."

- **Two new rules** that only remove trades from an old one:
  - `rsi_weak_market`: buy after a sharp fall, but only while IHSG is below its
    200-day average.
  - `volume_spike_calm`: buy after heavy trading, unless the price already jumped
    more than 10% that day.
- **A rule gate** (`backtest/gate.py`): passes or fails a whole rule, with a reason.
- **A silent trial** (`signals/trial.py`, `idx trial`): rules that pass are followed
  every evening in their own tables. Telegram never hears of them.
- **The dashboard** shows the gate on Strategies and the trial on Live.

```
idx backtest --> backtest.rule_gate --> build_trial_snapshot --> signals.trial_snapshots
     |                                                                   |
     +--> build_snapshot (old rules only) --> signals.snapshots          |
                                                   |                     |
evening:          idx signals --> Telegram digest <+                     |
                       | then                                            |
                  idx trial --> signals.trial_* --> fct_trial_signal <---+
                                                         |
                                                  dashboard, Live page
```

## What was wrong

The old test asks of every **stock**: did this rule make money here, over at least
15 trades? With 917 stocks, two things go wrong.

1. **It rewards rules that trade a lot.** 203 of the 208 pairs in the live list are
   `volume_spike`, whose average trade made money in 1 of 4 years. `rsi_reversion`
   made money in all 4, but trades each stock too rarely to reach 15.
2. **A stock's good record is mostly luck.** With only what was known at the end of
   2025, the test picks pairs that won 34.0% of their 2026 trades and lost 5.6% on
   average. *All* `volume_spike` trades of 2026 also lost 5.6% on average. The
   choosing added nothing.

## Mean against day mean

This is the idea to understand best. Say a rule gives:

| Day | Signals | Result of each |
|---|---|---|
| Monday | 3 stocks | +10%, +10%, +10% |
| Tuesday | 1 stock | -8% |

- **Mean** (every trade counts the same): (10 + 10 + 10 - 8) / 4 = **+5.5%**
- **Day mean** (every day counts the same): (10 + (-8)) / 2 = **+1.0%**

Someone with the same money each evening gets the day mean. On its busiest day
`rsi_reversion` named 55 stocks. Nobody buys 55 stocks at Rp10 million each, so a
mean that rests on that day describes a trade you could not have made.

It changes the verdict. `rsi_reversion` averages +3.7% per trade, but +0.5% per day.
`bollinger` is above zero per trade and **below** zero per day.

## The gate, and what it says

On closed out-of-sample trades, a rule passes when:

1. at least 3 of the last 4 test years are good. Good = mean **and** day mean above
   zero, with at least 30 trades in that year;
2. both averages over all years are above zero;
3. both beat the best of 20 repeats with random dates.

| Rule | Trades | Won | Mean | Best random | Day mean | Best random | Good years | Passes |
|---|---|---|---|---|---|---|---|---|
| `rsi_weak_market` | 672 | 60.0% | +5.7% | +1.6% | +2.3% | +1.8% | 4 of 4 | **yes** |
| `rsi_reversion` | 943 | 57.1% | +3.7% | +1.4% | +0.5% | +1.4% | 2 of 4 | no |
| `donchian` | 4,683 | 41.4% | +3.1% | +2.2% | +2.0% | +1.9% | 2 of 4 | no |
| `volume_spike_calm` | 9,113 | 41.5% | +2.0% | +1.0% | +1.0% | +1.1% | 2 of 4 | no |
| `ma_cross` | 2,999 | 39.7% | +1.8% | +1.5% | +2.0% | +1.6% | 2 of 4 | no |
| `bollinger` | 3,477 | 54.1% | +0.8% | +0.6% | -0.3% | +0.9% | 2 of 4 | no |
| `volume_spike` | 12,276 | 38.9% | +0.6% | +0.8% | -0.2% | +0.8% | 1 of 4 | no |

How to read this honestly:

- **The 10% filter helped, but not enough.** It lifted the win rate from 38.9% to
  41.5%. A better version of a weak rule can still be a weak rule.
- **`rsi_weak_market` is promising, not proven.** Per day it beats the best random
  repeat by only half a percentage point. 37% of its trades fall on 10 days.
  Resampling whole months gives a 95% range for the day mean of about -1.6% to
  +6.2%, and zero is inside it.
- **We chose the filters after seeing these years.** About 40 combinations were
  tried. Walk-forward protects the *settings* from hindsight, not the *idea*.

## Why a trial, and why silent

The last point cannot be fixed with more analysis: the past has been used up. Only
days that had not happened when the rule was chosen can test it. So the rule runs
forward, and nobody is told its signals, because an unproven rule should not move
anyone's money.

A dry run shows why patience matters. Pretending the trial had started in October
2026, the rule won 61% of 139 closed trades with a mean of +4.4%. That looks great.
But its day mean was **-1.3%**, and IHSG itself gained 3.9% over the same holding
days. (Those weeks are also in the backtest, so this is no evidence, only practice
in reading the page.)

**When may a trial rule be proposed for the digest?** Fixed before the first signal:

- at least 40 closed trial trades, from at least 15 signal days in 3 calendar months;
- mean and day mean above zero;
- mean above IHSG's over the same holding days;
- it still passes the gate on the latest backtest.

Then you decide, with a new short design that must also cap the entries per day.

## Walk the code

### `backtest/data.py`: the market flag

`market_weak(ihsg)` says per day whether IHSG closed below its 200-day average.
`load_prices` puts it on every stock's frame, because the backtest, the live replay
and the trial all load prices there: one definition, so no disagreement. A missing
newest close takes the last known one. Before 200 closes exist the answer is False:
unknown never opens a trade.

### `strategies/rsi_weak_market.py` and `volume_spike_calm.py`

Each inherits from its parent and only removes entries. The `round(9)` in the second
is there because 1100 / 1000 - 1 is 0.10000000000000009 for a computer: without it
"exactly 10%" would count as more than 10%.

`on_trial = True` is the lock. `build_snapshot` drops such rules, so they cannot
enter the list the digest is built from. In SQL, `may_signal` is false for them too.

### `backtest/gate.py`

`rule_gate` returns one row per rule with every number and the first reason it
failed. The last four years are those of the *run*, not of the rule: a rule that was
idle in a bad year may not swap it for an older good one. Any comparison with a
missing number is false, so missing data can never pass a rule.

### `signals/trial.py`

The same steps as the evening digest without the sending: find the days not yet
logged, replay each as it looked then, log the decisions, rebuild the positions.

- **Same engine.** It calls the same `replay()`, so fills, fees, price limits and
  exits are those of the backtest.
- **Frozen decisions.** A logged day is never recomputed, because dividends rewrite
  old adjusted prices.
- **Separate tables.** `store.py` functions take `trial=True` and use `trial_*`.
- **It cannot send.** A test reads the file's imports and fails if anything
  Telegram-like appears.
- **It comes last in `daily.yml`.** If it breaks, the digest is already out, and the
  alert says the digest is not affected.

### `macros/signal_lifecycle.sql`

`fct_signal` and `fct_trial_signal` are the same SQL on two source tables. One macro
holds it, so live and trial returns are always computed the same way.

## Try it

```
uv run idx backtest --target dev          # about 3 minutes; ends with "1 of 7 rules pass the gate"
uv run idx backtest-report --target dev   # see "Which rules pass the gate"
uv run idx trial --target dev             # follows the passing rules, sends nothing
```

```sql
SELECT strategy, passes, fail_reason, years_positive, mean_net, day_mean_net
FROM backtest.rule_gate ORDER BY passes DESC, mean_net DESC;
```

## Interview questions

**1. You improved the win rate. How do you know it is not overfitting?**
I do not know yet, and I built the system to find out. Settings are chosen
walk-forward, but I picked the filters after seeing all the years. So the rule runs
on new days in silence, and the criteria to promote it were written down first.

**2. Why not simply raise the win rate?**
Because it is easy and can cost money. Selling `volume_spike` trades at +10% raised
the win rate of 2025-26 from 41% to 49% and cut the average profit from 2.2% to 0.7%.
It sells the winners early and keeps the losers. What counts is the average result,
and whether it holds in most years.

**3. What is the day mean, and why does it matter?**
It averages each signal day first, then the days. Signals come in bursts, and trades
on one day are not independent: they share the same market. Counting 55 trades of one
crash day as 55 pieces of evidence overstates both the profit and the certainty.

**4. How do you make sure an experiment cannot leak into production?**
Four layers: a flag on the class that the live snapshot filters on, separate tables,
no Telegram secret on that workflow step, and a test that the module imports nothing
that can send. A test also compares the live output with and without a trial running.

**5. What would make you drop `rsi_weak_market`?**
Failing the gate in a later month, which stops new trial entries by itself, or a trial
with a day mean at or below zero after enough signal days. I would not change the rule
and keep the same trial: a changed rule starts a new one.

## Known limits

- **Survivorship flatters this rule most.** 31 delisted stocks have no prices, and a
  rule that buys sharp falls would probably have bought some of them.
- **The 2023 test year tunes on only 63 trades**, since the 200-day average first
  exists in September 2022.
- **It will often be silent.** It never fires while IHSG is above its 200-day average,
  and fired on 217 days in about four years.
- **No portfolio yet.** Nothing limits how many positions are open at once. That needs
  its own design before any of this could guide real money.
- **The backtest's "qualifying pairs" count now includes the new rules**, so it is
  higher than before. Only old rules can send.
