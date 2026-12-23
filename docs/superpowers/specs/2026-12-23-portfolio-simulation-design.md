# Portfolio simulation: what if you had followed this with limited money?

Date: 2026-12-23. Builds on `2026-12-08-phase-4-backtest-design.md` and
`2026-12-16-rule-gate-and-trial-design.md`; where this document is silent, those
rule. Status: approved by the owner on 2026-12-23.

## Intent

The owner gets a digest with several signals in the morning, has limited money,
and asked how to decide. The backtest cannot answer that: it judges every trade
alone, as if there were always money for the next one. This design replays the past
day by day with one balance and answers two questions:

1. Would following the digest, or any single rule, have made money?
2. On a crowded morning, does picking the stock with the best record beat picking
   at random?

It is also a learning and CV project, so an honest "no" is a good result.

## What we know already

Measured on the local warehouse (data to 2026-12-04).

- **There are more signals than money.** The pairs on today's list gave about 5
  buys a day in 2023-2026 and had 71 positions open on average, 131 at the peak.
- **Today's list contains hindsight.** Pairs qualify on their 2023-2026 trades, so
  replaying those years with today's list grades them on the exam that picked them.
- **Without hindsight the digest lost.** With the list rebuilt each month from trades
  already closed, no pair qualifies before September 2025. From then on: 880 trades,
  39% won, mean -0.9%. In 2026: 572 trades, 33% won, mean -5.3%. The same rules on
  stocks *not* on the list: -5.7%. The 16 December design found the same for the
  list known at the end of 2025.
- **2026 was a bad year for everyone.** IHSG fell about 38%. Every result needs IHSG
  next to it.
- **The record is often empty.** Share of signals whose stock already had 5 closed
  trades under that rule: `volume_spike` 67%, `donchian` 29%, `rsi_weak_market` 0%.
  So question 2 can be answered for the volume rules and hardly for the rare ones.

## Goals

- One simulator for the digest and for each of the seven rules.
- Best record first, shown against 1,000 random picks.
- Balance over time, the worst fall, and IHSG over the same days.
- A page the owner can read on a phone in a minute.

## Non-goals

- Any change to the digest, its list, the rule gate or the silent trial.
- Advice on what to buy today, or connecting to a broker.
- Combining rules into one portfolio, stop-losses, or borrowing.
- Following the owner's own real trades.

## Anti-goals

- Choosing the best-looking setting afterwards and calling it the result. The main
  setting is fixed below, before anything has been run.
- A number that used information from after its day.
- Real tickers in public output.

## Approaches

**What to replay**

- A. The digest only. Simplest, but covers 14 months and mostly confirms a loss.
- **B. The digest and each whole rule. Picked by the owner:** the same simulator,
  almost four years, and it can point to something better.
- C. Re-run the whole backtest for every month. Closest to live, much slower, and
  unlikely to change the answer.

**Which stock to take on a crowded morning**

- **A. Best record first, against random. Picked by the owner.**
- B. Most traded first. Easy to fill, but ignores the record.

## Decisions

Everything in this section is the author's proposal unless marked "owner".

### What gets replayed

The trades already saved in `backtest.trades`, including those still open at the end
of the data (leaving them out would hide today's losses). Two periods, because the
digest's list did not exist earlier:

| Period | Portfolios |
|---|---|
| From 1 January 2023 | the seven rules, each on every stock |
| From the first month the digest had a list (now September 2025) | the digest and the seven rules |

Each portfolio in each period starts fresh with the full starting money.

**The digest's list, without hindsight.** On the 1st of each month, use only trades
closed before that day. A pair is on the list with at least 15 of them and a mean
above zero, if its rule is positive overall on the same trades and is not a trial
rule. This is the live rule (`walkforward.qualify` plus `on_trial`), applied to what
was known then. The list decides for signals from that day until the next 1st.
(Live, the backtest runs on the evening of the 1st, so there it starts a day later.)

### The main setting

- Start: **Rp100 million**.
- At most **10 positions** at once, and at most **2 new buys a day**.

Also run, to see how much the setting matters: 5, 10 or 20 positions with 1, 2 or 5
new buys a day (nine combinations including the main one).

### Choosing the starting money (added on the owner's request, 2026-12-23)

The owner can pick the starting money on the page: **Rp10, 25, 50, 100 or 250
million**. Each amount is really simulated, with 10 positions and 2 new buys a day.
Scaling one result up or down would be wrong: shares come in lots of 100, so a small
account cannot buy expensive stocks, and a large one meets the 5% limit more often.

Rp100 million stays the main setting and the one the page opens on; the nine
combinations of limits are run for that amount only. Not chosen: typing any amount.
The page would have to run the simulator itself, on a server that only reads results.

### One day in the simulation

1. **At the open**, take the day's possible buys: saved trades of this portfolio with
   this entry date. Skip a stock that is already held.
2. Put them in order (next section). Buy from the top until a limit is reached: new
   buys for the day, positions, or cash.
3. **Size:** yesterday's closing balance divided by the maximum number of positions,
   rounded down to whole lots of 100 at the entry price. Never more than the cash
   left, and never more than 5% of the stock's 20-day average value traded on the
   signal day (the backtest's own limit). If that is less than one lot,
   take the next stock.
4. **Sales** follow the saved trade: same day, price and fees. The money and the free
   place can be used from the **next** trading day, because the morning's orders are
   placed before a sale is certain. A stock that stopped trading for good is not sold:
   the saved trade closes it because it knows the future, so here the money and the
   place stay stuck at the last price (found in the review, 2026-12-23).
5. **At the close**, balance = cash + every position at that day's adjusted close.
   A day without trading keeps the last known price. On the first day, "yesterday's
   closing balance" is the starting money.

**Fees follow the backtest's own formula.** Cash paid = shares x entry price. Money
back = cash paid x (1 + `net_return`), which already holds both fees, so neither is
charged again. In between, a position is worth cash paid x (1 - buy fee) x (adjusted
close / adjusted open on the entry day). A trade still open at the end of the data is
valued this way too, not sold. Idle cash earns nothing.

A trade that was skipped for lack of money still blocks a new signal on the same
stock until it would have closed. The digest behaves the same way.

### Best record first (owner)

Score = the stock's average result under this rule, from trades closed before the
signal day, pulled towards the rule's own average when there are few of them:

    score = (sum of the stock's results + 5 x the rule's average) / (number of trades + 5)

Without this, a stock with one lucky trade would beat a stock with twenty good ones.
A stock with no trades gets the rule's average; before the rule has any closed trade,
every score is equal. Ties are broken by random numbers with a fixed seed.

For the digest, stock and rule together count as the pair, so the score is the same
kind of number the digest prints as "mean". If one stock is signalled by two rules
on the same day, the higher score is taken.

### Random picks

The same day, limits and sizes, but the order is random. 1,000 runs for the main
limits at each of the five amounts, 100 for each of the other eight combinations. Every
portfolio, period and combination of limits has its own random numbers, so adding a rule
cannot change another one's result. The five amounts share theirs, so they differ only
by the money.

**"The record helps" needs a final balance above 99% of the random runs**, the same
bar as the rule gate. Otherwise the page says "no better than random". When fewer than
half of the buys were stocks with at least 5 earlier trades, it says "too little
history to tell", whatever the numbers.

### What is kept

- `backtest.portfolio_results`: one row per portfolio, period, amount and setting. Final
  balance and worst fall for best record, and for the 5th, 50th and 95th percentile of
  the random runs; the share of random runs beaten; trades taken, win rate, share of
  possible buys skipped, average share of money invested, share of buys with 5 earlier
  trades; IHSG's result and worst fall over the same days.
- `backtest.portfolio_daily`: main limits only, for each amount. Per day the balance for best record,
  the 5th, 50th and 95th percentile of the random runs (each day on its own), and
  the same money in IHSG.

Both carry the backtest's `run_id` and are replaced together in one transaction.

### Running it

- New command: `idx portfolio --target dev|prod`. It reads saved trades and prices, so
  it can be repeated without the long backtest.
- `monthly-backtest.yml` runs it as a step after `idx backtest`. If it fails, the
  backtest and the live list are already saved; the job fails and says so.
- Printed: how many portfolios were run and how long it took. No tickers.
- Target: under 20 minutes on GitHub (the job may take 90).
- `idx backtest-report` gets a section with both periods and the nine settings.

### Where the owner sees it

A new dashboard page, "Portfolio", linked like the others. Numbers below are made up:

    What if you had followed this?
    At most 10 stocks, 2 new buys a day, after fees

    Starting money  [ Rp10m | Rp25m | Rp50m | (Rp100m) | Rp250m ]
    [ The digest                      v ]     [ Since 2023 | Since Sep 2025 ]

    Rp100m became  Rp81m      Worst fall  -34%
    IHSG instead   Rp69m      Worst fall  -41%

    (line: best record.  grey band: 90% of the random runs.  dashed: IHSG)

    Did it make money? No
    Did it do better than IHSG? Yes
    Did picking by record beat random picks? No (better than 412 of 1,000)

    All portfolios          best record   random (middle)
    The digest                 Rp81m          Rp83m
    Oversold bounce, weak      ...

    > Other limits (5, 10, 20 stocks; 1, 2, 5 buys a day)
    > What this leaves out

- Opens on the digest. "Since 2023" is not offered for the digest.
- Both trial rules carry a line: "Chosen after seeing these years, so this looks
  better than it is. The silent trial is the fair test."
- If the tables are missing or belong to another backtest run, the page says the
  simulation has not been run for the latest backtest, and shows no numbers.

## What this leaves out (shown on the page)

- The rules were chosen knowing 2023-2026, most of all the two trial rules.
- Settings are renewed once a year here, but monthly in the live system.
- A signal that could not be bought at the open (limit up, no trading) is not in the
  saved trades. In real life you might have picked it and missed another one.
- Stocks now under special monitoring are left out of the live list, but their past
  board is unknown, so here they are included.
- Stock results include dividends; IHSG does not. This favours the stocks a little.
- Some delisted stocks have no prices, which flatters rules that buy after a fall.

## Testing

- Small hand-made cases with the balance worked out by hand: one trade with fees, a
  split and a dividend during a hold, a lot too expensive, cash running out, the 5%
  limit, both caps, and money from a sale not usable until the next day.
- With one position at a time and enough money, the balance equals the trades'
  returns compounded (apart from lot rounding).
- **No hindsight:** changing or removing any trade that closes after day t changes no
  pick, size or list on or before day t. The same for prices after day t.
- The monthly list on the last date equals `walkforward.qualify` on the same trades.
- Same seed, same result; adding a rule changes no other portfolio.
- With all records equal, best record lands inside the random range.
- Page tests: no tables, another run's tables, "too little history", trial-rule line.
- The live tables, the digest and the trial are untouched. Public output has no
  tickers.

## Order of work

1. The simulator and its hand-worked tests.
2. The monthly list, the score and the random runs.
3. Tables, command, report and workflow step.
4. Dashboard page and study notes (`docs/study/phase-6.md`).

## Left to the builder

Module layout, exact column names, and how to make 87,000 runs fast enough.
