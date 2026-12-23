# Phase 4 study guide: the backtester

Written for you, the owner, to read before an interview. Jargon is explained
the first time it appears. Everything here was checked against the code as of
the Phase 4 commits; the file names tell you where to look. Only totals and
per-strategy numbers appear here, never per-stock results: the signals and
data stay private and the repo may go public.

## What we built

A backtest asks: "if I had followed this trading rule in the past, what would
have happened?" Phase 4 answers that for five rules on every IDX stock, under
the real rules of the exchange, and then asks the harder question: "is the
answer better than luck?"

- **An in-house engine** (`backtest/engine.py`) that turns "buy" and "sell"
  flags into trades with IDX realities: fees, 100-share lots, the daily price
  limits (ARA/ARB), tick sizes, a liquidity cap, a fixed IDR 10 million
  position, entry at the next day's open.
- **Five strategies** (`backtest/strategies/`), one small file each.
- **Walk-forward testing** (`backtest/walkforward.py`): tune on the past, trade
  the next year, step forward. Only these out-of-sample trades are reported.
- **A chance baseline** (`backtest/baseline.py`): how many stock x strategy
  pairs would "qualify" by luck alone.
- **Storage and marts** (`backtest/store.py`, `transform/models/backtest/`):
  results land in a `backtest` schema, dbt turns them into two clean tables.
- **A report** (`backtest/report.py`) and **a monthly GitHub job**
  (`.github/workflows/monthly-backtest.yml`).

The data flow:

```
marts.fct_daily_price  --load_prices-->  one DataFrame per stock
 (phase 2)                                      |
seeds/idx_trading_rules.csv --Rules-->  engine.simulate  <-- strategies
                                                |
                    walkforward: tune (past) -> trade (next year), 4 folds + live
                                                |
                    baseline: random twins of every trade, 20 seeds
                                                |
              store.write_results --> backtest.* tables --dbt--> marts
                                                |
                                        report.py -> data/reports/*.md
```

What it cannot do: it does not combine positions into one shared portfolio
(each strategy x stock is simulated alone), it does not send signals (phase 5)
and it uses only end-of-day prices, so it cannot see intraday moves.

## The real results (read this first)

Run on the laptop on 2026-12-08, data to 2026-12-04: **917 stocks**, **5
strategies**, **24,378 closed out-of-sample trades** (plus 261 still open on
the last day, left out of every number), **2.7 minutes** of wall time. The
test years are 2023, 2024, 2025 and 2026 to date.

| Strategy | Trades | Win rate | Mean net / trade | Qualifying pairs | By chance |
|---|---|---|---|---|---|
| bollinger | 3,477 | 54.1% | 0.8% | 0 | 0.0 |
| donchian | 4,683 | 41.4% | 3.1% | 5 | 5.8 |
| ma_cross | 2,999 | 39.7% | 1.8% | 0 | 0.0 |
| rsi_reversion | 943 | 57.1% | 3.7% | 0 | 0.0 |
| volume_spike | 12,276 | 38.9% | 0.6% | 206 | 153.9 |
| **all** | **24,378** | | | **211** | **159.7** |

Next to buy-and-hold, like for like (the median over stock x strategy pairs,
each measured over the same out-of-sample window; IHSG, the index, fell 21.0%):

| Strategy | Strategy return (median pair) | Buy-and-hold (median) |
|---|---|---|
| bollinger | +0.2% | -17.4% |
| donchian | -11.1% | -15.4% |
| ma_cross | -3.7% | -17.4% |
| rsi_reversion | +4.5% | -30.2% |
| volume_spike | -20.6% | -16.5% |

How to read this honestly:

- 211 pairs passed the qualification test, but luck alone would pass about
  160. The surplus is small and sits entirely in `volume_spike` (206 vs
  153.9). `donchian` is at chance (5 vs 5.8). The other three have none, and
  none by chance either, because their pairs rarely reach 15 trades.
- The mean net return per trade is positive for every strategy (0.6% for
  `volume_spike` up to 3.1% for `donchian` and 3.7% for `rsi_reversion`), yet
  three of the five median pair returns are negative. A mean per trade and a
  median per pair measure different things (a mean can be moved by a few large
  trades, and trades compound), so do not mix them up.
- `rsi_reversion` and `bollinger` were mostly in cash (median time in market
  2.5% and 7.1%), so their small positive medians say little about skill.
  `volume_spike` trades a lot (12,276 trades) and was in the market far more
  (median 23.5%), paying fees each time.
- **The lesson: almost nothing beats luck, and that is a finding, not a
  failure.** An honest test that says "no proven edge" is worth more than a
  flattering one. This is exactly what the chance baseline was built to show.

## Walk the code

### `rules.py` and `seeds/idx_trading_rules.csv` (the IDX rules)

Rules change over time, so they are data, not constants. The seed has one row
per rule, date range, board and price band: "from `valid_from` to `valid_to`,
for prices in (`price_min`, `price_max`], this rule has this `value`".
`Rules.load` reads it (the `#` comments are skipped), fills blank ends with
"forever", and calls `_check_tiling`, which fails at load time if any rule
has a gap, an overlap or no open end. Catching that once is better than a
crash in the middle of a monthly job.

Terms: **ARA** (auto rejection atas) and **ARB** (auto rejection bawah) are
the daily upper and lower price limits. IDX rejects any order beyond a
percentage of the previous close. A **tick** is the smallest allowed price
step (Rp1 below 200, Rp2 below 500, Rp5 below 2,000, Rp10 below 5,000, Rp25
above). `ara_price` rounds down to the tick and `arb_price` rounds up, so the
limit is never crossed by rounding. Fees default to 0.15% buy and 0.25% sell,
a typical retail broker (commission, levy, VAT; sell adds income tax). These
are not IDX-set, and brokers differ.

**The ARB history** (the lower limit is the part that changed; ARA stayed 35%
under Rp200, 25% to Rp5,000, 20% above):

| From | To | ARB |
|---|---|---|
| 2021-12-01 | 2023-06-04 | 7% for every price (asymmetric, since the 2020 pandemic) |
| 2023-06-05 | 2023-09-03 | 15% |
| 2023-09-04 | 2025-04-07 | symmetric with ARA: 35% / 25% / 20% |
| 2025-04-08 | 2026-10-18 | 15% |
| 2026-10-19 | now | 7% again |

**Sources, and why they are weaker than you would like.** idx.co.id refuses
automated access (HTTP 403) and we do not work around it. The decree numbers
and dates in the seed header therefore come from news sites and exchange
notice mirrors (Bisnis, Katadata, CNN Indonesia, Antara, Bareksa, ASEAN
Exchanges), cross-checked between at least two outlets. One row is marked
unverified: the ARA percentages are confirmed for 2022 onward, but not tied
to a specific decree or to our 2021-12-01 start. The header also lists a known
limit: since 2026-09-28 stocks priced Rp1 to 10 have a fixed Rp1 limit, which
the table cannot express. If asked "how do you know the rules were right?",
say this plainly: verified from secondary sources, not from the exchange.

**Speed.** The engine asks for a rule several times per trade, and a pandas
filter cost about 400 microseconds each; a full run makes millions of lookups.
`Rules.__init__` now splits the rows once into plain tuples and `_value`
remembers each (rule, day)'s price bands in a dictionary; measured during
development, a lookup dropped to about 1 microsecond. That is what lets a full
run finish in about 3 minutes locally.

### `data.py` (reading the marts)

`load_prices` reads `marts.fct_daily_price` in one query and splits it into one
DataFrame per stock (the index is excluded; it is never traded).
`load_ihsg` gives the index for the benchmark. `load_companies` adds
`board_history_unknown`. `load_prices` also computes `adv20`, the 20-day average daily
value traded, with a backward-looking `rolling` window, so it cannot see the
future.

Two price families, on purpose. **Indicators use adjusted prices** (`adj_*`),
so splits and dividends do not create fake jumps. **Fills, lots, ticks and
limits use traded prices** (`*_traded`), the prices that existed in the market
that day.

### `engine.py` (one stock, one set of signals)

`simulate` is the heart. Read its module docstring, then the loop. The rules:

- Signal on day t's close; the order fills at day t+1's **open**. A decision
  never uses a price it could not have known.
- **Buy** is skipped (and counted) if there was no trade that day, if the open
  is at or above the ARA price (nobody is selling), if one lot costs more than
  the position (`zero_lots`), or if the position would exceed 5% of
  `adv20` (`liquidity`). Shares = whole lots of 100 that fit in IDR 10 million.
  A skipped signal is not retried.
- **Sell** (strategy exit or the 20-day time stop) fills at the next open. If
  that open is at or below the ARB price (nobody is buying), or the stock did
  not trade, the sell is retried every day until it fills; the position stays
  open, as in real life.
- **On a split day** the limits are worked out from the price of a new share, as IDX
  does: a close of Rp5,000 before a 1:5 split is a reference of Rp1,000. (Until
  December 2026 the old price was used, so a normal open looked locked at the lower
  limit and a few sales slipped.)
- One position per strategy x stock. Signals while holding are ignored.
- **Net return** uses adjusted prices between the two fills (so a split mid-hold
  is not a loss), after the buy and sell fees of the days they happened.
- **Exit reasons**: `signal`, `time_stop`, `forced_exit`, `open_at_end`,
  `fold_end`. The last two matter in walk-forward (below).

**Delisted or suspended stocks.** If a position is open and the stock never
trades again before the data ends (`data_end`, the last IHSG date), the engine
closes it at the last traded close and flags it `forced_exit`. The reason it
needs `data_end` as a separate argument: a delisted stock's data simply
stops, so without it "delisted" looks the same as "the data ends here". The
real outcome was probably worse (a suspended stock often cannot be sold at
all), and the report says so. 25 trades in the run were forced exits.

### `strategies/` (the five rules)

Each file is a small class with a `name`, a parameter `grid` (12 sets each, so
60 sets in total) and `signals(prices)`, which returns two boolean arrays:
`entries` and `exits`. The engine adds the one-position rule and a 20-day time
stop for every strategy. Long only (IDX retail shorting is not practical).
Every file's docstring explains the idea, the exact rule and why the grid
values were chosen.

| Strategy | Entry | Exit | Grid |
|---|---|---|---|
| `ma_cross` | fast average crosses above slow | fast crosses below slow | fast 5-20, slow 20-100 |
| `rsi_reversion` | RSI(n) crosses below a low level | RSI crosses above an exit level | n 7/14, low 20/25/30, exit 50/60 |
| `donchian` | close above the highest high of n days | close below the lowest low of m days | n 10/20/40/55, m 5/10/20 |
| `bollinger` | close below the lower band (n, k) | close back above the middle band | n 10/20/30/50, k 1.5/2/2.5 |
| `volume_spike` | volume above x times the 20-day average, close up | after h days | x 2/3/4, h 3/5/10/20 |

Things worth knowing for each file:

- Only `donchian` shifts its window by one row: it compares today's close
  with the highs of the **previous** n days, because including today's own
  high would make a breakout impossible. The cross rules (`ma_cross`,
  `rsi_reversion`) compare today with yesterday (`shift(1)`), and the moving
  averages and Bollinger bands include today's close, which is known at the
  close. `volume_spike` excludes today from its 20-day volume average.
- `rsi_reversion` uses Wilder's smoothing (`ewm(alpha=1/n)`), seeded with the
  first change; early values differ slightly from TA-Lib.
- **State-based entries.** `bollinger`, `donchian` and `volume_spike` fire on
  every day the condition holds, not once when it starts. After an exit the
  engine can therefore buy again the next day while the state still holds,
  paying fees again. That inflates trade counts (and `volume_spike` has by far
  the most trades). It is not a bug, but you must not read the counts as
  "independent ideas".
- `ma_cross` slow 200 is not in the grid because it would eat most of the 2021
  warm-up.

### The look-ahead test (`tests/test_backtest_strategies.py`)

**Look-ahead** means using information from the future. The worst bug a
backtest can have, because it makes results look wonderful and live trading
fail. The test (`test_no_look_ahead`) computes the flags on the full history,
then cuts the history after every row k, recomputes, and asserts that flags on
rows 0..k did not change. `test_look_ahead_guard_detects_leak` feeds it a
deliberately leaky strategy (peeks at tomorrow's close) to prove the test can
fail.

The interview story: the first version only tried three cut points and
**missed a one-day peek** (a `shift(-1)` leaks only on specific rows). The fix
was to check every cut point. Lesson: a test that cannot fail on a known bug
proves little, so test the test.

### `walkforward.py` (tuning without cheating)

**The problem.** Every strategy has parameters. If you pick the ones that did
best on all the data and then report how they did on that same data, the
number is fantasy (that is *overfitting*, or *in-sample* testing).

**The cure: walk-forward.** For test year Y, choose parameters using only data
before Y, then record how that choice traded during Y (out-of-sample), then
step forward a year. The folds (`folds`):

| Fold | Tuned on | Traded |
|---|---|---|
| 2023 | 2021-12 to 2022 | 2023 |
| 2024 | 2021-12 to 2023 | 2024 |
| 2025 | 2021-12 to 2024 | 2025 |
| 2026 | 2021-12 to 2025 | 2026 to date |
| live | everything to the run date | nothing |

Data starts 2021-12-01 (the backfill start), so there is no earlier year. The
window **expands** (always from the start), so later folds tune on more data.
Known limit: the 2023 fold tunes on only about one year, and the slow moving
averages (100 days) use a big part of it just to warm up, so its tuning is the
weakest. The report shows each fold's parameters and how many different sets
were chosen (stability).

**How a set is chosen** (`choose_params`): per strategy, pooled over all stocks
(not per ticker, which would just fit noise), the highest mean net return per
tuning trade, among sets with at least 30 tuning trades. A tie goes to the set
with more trades.

**Tuning never sees test-year prices.** A tuning simulation stops at the last
row on or before the tune end (`end_idx`), and a position still open there is
closed at that row's close, flagged `fold_end`. Without this, a tuning trade
that began in December would be scored using January prices, which belong to
the test year. A test (`test_tuning_never_uses_test_year_prices`) changes the
later prices and asserts earlier folds do not change.

**Out-of-sample trades** for fold Y are made by simulating the chosen set over
the whole history and keeping trades whose **entry** date is in Y. Simulating
the whole history means a position that set would hold from late Y-1 blocks
early entries in Y. This approximates live trading rather than replaying it:
the set chosen for Y-1 may differ, so that position may belong to another set
or never have been opened. The one-position rule is enforced across the
stitched sequence: if a Y-1 trade is still open when a new entry of Y's set
fires in the same stock, the new trade is dropped and counted as `overlap` in
the skips table (on the real run, 94 trades, 88 of them volume_spike). The
reverse case, a phantom Y-1 position blocking an early-Y entry, is not
corrected. A trade still open on the last data day is closed there and flagged
`open_at_end`; it is shown but left out of every number (it has no real exit).

**The `live` parameters.** Each run tunes once more on all data to the run date
and stores the result as fold `live`; phase 5's signals will use it. Is that
honest? Yes, because the out-of-sample record is the record of a *procedure*:
"tune on all past years, then trade the next period". The live set is exactly
that procedure applied to today. The 2023-2026 results do not describe the live
parameters' own past (they were chosen with that past); they describe how well
the procedure has worked, which is what we trust going forward.

### `baseline.py` (is it just luck?)

With 917 stocks, some pairs will pass any test by luck. A **pair qualifies**
with at least 15 out-of-sample trades and a mean net return above zero. (A
pair **may signal**, the `may_signal` flag phase 5 reads, only if it qualifies
*and* its strategy's pooled mean net return is above zero; the baseline
applies only the pair test.) The baseline shows how many pairs qualify with no skill at all: for each pair, take
its real trades, keep each one's holding length, but give it a random entry
date in the same test years, with no overlaps (one position at a time). The
random trades go through the **same engine and fill rules** (ARA, liquidity,
lots, no-trade days). Apply the same test; repeat with 20 fixed seeds
(`default_rng(seed)`, 0 to 19) so the numbers are reproducible; average.

The interview story: the first version dropped random draws that overlapped,
which left random pairs with fewer trades, so fewer reached 15, so luck was
**understated** and the real strategy looked better than it was. The fix
(`random_entries`) packs the trades as non-overlapping blocks with random
gaps, so every real trade has a random twin.

### `store.py` and `transform/models/backtest/`

Python writes five tables in schema `backtest`: `runs` (one row: id, time,
git commit, data end, grid sizes, coverage counts), `trades`, `fold_params`,
`skips` and `chance_baseline`. Each run **replaces** the previous one inside
one transaction, so a failure halfway leaves the old run intact, and every
row carries the `run_id`. The marts carry it too, and `backtest-report` refuses
to run (exit 1, "rerun `idx backtest`") if the marts' `run_id` differs from the
latest run, which happens when dbt fails after the tables were written. The table definitions live in one place and both
`CREATE TABLE` and `INSERT` are generated from them.

dbt then builds two marts (tag `backtest`): `fct_backtest_trade` (one row per
trade, with the `board_history_unknown` flag) and `fct_strategy_performance`
(one row per strategy x stock: trades, win rate, compounded return, max
drawdown, exposure, buy-and-hold and IHSG over the same window, the
qualification flags `pair_qualified` and `strategy_qualified`, and
`may_signal` = both). The qualification rule is visible in SQL, and a test
checks that it matches the Python `qualify`. CI never runs these models on
real data; it uses made-up sample data.

### `report.py` and the CLI

`uv run idx backtest --target dev|prod` runs everything: load, engine, baseline,
write, dbt. `uv run idx backtest-report --target dev|prod` writes
`data/reports/backtest-YYYY-MM.md` (git-ignored: it contains per-stock
results). The report reads only the warehouse, never the engine. It states
every parameter set tried, every skip count and the survivorship warning.

**Medians and like-for-like.** A first version showed a *mean* buy-and-hold
of about +58% next to strategies that looked weak, while the typical stock had
fallen about 17% and the index 21%. A few stocks multiplied many times (the
report counts how many rose over 300%), and they drag a mean far above what a
typical stock did. Now the pooled table uses medians per pair and compares the
same pairs over the same window, and shows the mean only as labelled context.
It is a good story about misleading averages: always ask whether a number
describes the typical case or an outlier.

### The monthly job

`.github/workflows/monthly-backtest.yml` runs on the 1st at 13:00 UTC (20:00
Jakarta), after the daily job, and on demand. It runs `idx backtest --target
prod` against MotherDuck. It shares the `motherduck-writes` concurrency group
with `daily.yml`, so the two never write at once. The job log shows only
counts (stocks, closed trades plus open ones, qualifying pairs, chance, minutes),
never per-stock results. The token is exposed to the run step only.

## Known limits (say these before the interviewer does)

- **Survivorship bias.** Only 1 of 32 delisted stocks has prices; 31 do not.
  We cannot test the stocks that died, so results are biased **upward**.
- **Board history unknown.** `dim_company.board` is today's board. All history
  is tested with main-board rules. 82 stocks now on the acceleration or
  special-monitoring boards are still tested that way but flagged
  (1,366 trades), because their older limits may have differed.
- **Tick-inconsistent rows.** About 1% of traded rows have
  `is_tick_consistent` false (Yahoo applied an adjustment we do not record), so
  their traded prices can be slightly wrong. Lot rounding and the ARA/ARB
  limit checks use traded prices and can be off on those rows; returns use
  adjusted prices and are unaffected.
- **Forced exits** (25) are closed at the last traded close; the real result
  was probably worse.
- **State-based entries** inflate trade counts (above).
- **The 2023 fold** tunes on about a year of data (above).
- **ARA/ARB** history comes from secondary sources, and the Rp1-10 fixed limit
  since 2026-09-28 is not modelled.
- **The pair test picks mostly noise.** It judges single stocks, and their record
  barely carries over to the next year. Phase 5c adds a test of the whole rule
  (`docs/study/phase-5c.md`).
- **Four test years**, a window in which the index fell 21% overall: the
  results say little about other market conditions.
- **Trying many things.** 60 parameter sets x 917 stocks were tried; the more
  you try, the more luck looks like skill. That is why the chance baseline
  exists and why the report prints the number of sets tried.

## Try it

```
uv run idx backtest --target dev          # about 3 minutes, no network
uv run idx backtest-report --target dev   # then open data/reports/backtest-*.md
```

Run `idx backtest` with nothing else holding `data/warehouse.duckdb` open: the
file allows one writer. Then query the marts:

```sql
-- how many pairs qualify, per strategy
select strategy, count(*) filter (where pair_qualified) as qualifying, count(*) as tested
from marts.fct_strategy_performance
group by strategy order by strategy;

-- which parameters were chosen each fold
select strategy, fold, params_key from backtest.fold_params order by 1, 2;
```

Read `tests/test_backtest_engine.py` for hand-computed examples (lot rounding,
ARA no-fill, ARB retry, fees, a split during a hold, a position open at the end):
each test is a tiny trade you can check on paper.

## Interview questions

**1. Why did you write your own backtester instead of using backtrader or vectorbt?**
Those libraries do not model IDX rules out of the box (changing ARA/ARB
limits, ticks, 100-share lots, a liquidity cap, sells that cannot fill at the
lower limit), though custom code could add them. My reasons: every line is
small enough to test and explain, and the dated rules live as data in a seed
file. The cost is that I had to test it carefully (hand-computed fixtures).

**2. What is look-ahead bias and how do you prevent it?**
Using information that was not available at the time of the decision. A signal
on day t uses data up to t's close, and the order fills at t+1's open. A test
cuts the history after every row and checks earlier flags do not change. The
first version only used three cut points and missed a one-day peek, so now
every cut point is checked and a deliberately leaky strategy proves the test
can fail.

**3. Why walk-forward instead of one train/test split?**
One split judges only a couple of years and depends on where you cut. Rolling
one year at a time gives about 3.9 judged years, and each year's parameters
were chosen without seeing it. The cost: the first fold tunes on only about a
year.

**4. How do you stop tuning from peeking at the test year?**
Tuning simulations stop at the fold's last day, and a position still open is
closed there (`fold_end`) instead of continuing into the test year. A test
changes later prices and asserts earlier folds do not move.

**5. If parameters for the live signals are tuned on all data, how is that honest?**
The out-of-sample record is not the record of one fixed parameter set; it is
the record of a procedure: tune on all past years, trade the next. The live set
is that same procedure applied today, so the track record is the right
evidence for it. It would be dishonest to show the live set's results on the
years it was tuned on, and we never do.

**6. What does the chance baseline show, and what did you find?**
For each strategy x stock pair we give the pair's trades random entry dates
(same holding lengths, same fill rules), repeat 20 times, and count how many
pairs "qualify" (at least 15 trades, positive mean). That is how many luck
alone produces: 159.7 on average versus 211 real, mostly `volume_spike`
(206 vs 153.9). Donchian was at chance (5 vs 5.8). Almost nothing beats luck.

**7. What is survivorship bias, and how big is it here?**
Testing only companies that still exist, so the losers that vanished are
missing and results look better than reality. We have prices for 1 delisted
stock and none for 31. The report states it and says results are biased
upward.

**8. A mean buy-and-hold of +58% beside a typical stock down 17%: what happened?**
A handful of stocks rose many times (the report counts those above +300%),
which pulls the mean up. The median describes the typical stock. The first
report version compared a mean to strategy numbers; now the table uses medians
and like-for-like pairs per window, with the mean shown only as labelled context.

**9. How do you model ARA and ARB, and why a table?**
Orders beyond a percentage of the previous close are rejected. A buy that opens
at the upper limit has no sellers, so it is dropped; a sell that opens at the
lower limit has no buyers, so it is retried each day. The lower limit went through
five regimes since late 2021 (7%, 15%, symmetric, 15%, 7%), so they are dated rows
in a seed file with a check that there are no gaps or overlaps. The sources are
news sites because idx.co.id blocks automated access.

**10. How did you make a 3-minute run out of something that was too slow?**
The rules lookup was the hot spot: a pandas filter at about 400
microseconds, called millions of times. Splitting the table into plain
tuples once and caching each day's price bands brought it to about 1
microsecond.
