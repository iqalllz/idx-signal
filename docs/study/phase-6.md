# Phase 6 study guide: following the signals with limited money

Written for you, the owner, to read before an interview. Checked against the code on
23 Dec 2026, with numbers from the backtest on data up to 4 Dec 2026. Only aggregate
numbers appear here, never stocks or signals.

## What we built

The backtest judges every trade alone, as if there were always money for the next
one. In real life there is not: on a busy day you can buy two of forty signals. So
the question was: **"If I had followed the digest with limited money, how would it
have gone, and does choosing by past record help?"**

The sentence to be able to say: "I replayed the digest as it would have looked on
each day, with a fixed balance, and compared my way of choosing with a thousand
random ones. It did better than the index, but I cannot show that the choosing helps."

- **A simulator** (`portfolio/simulate.py`): one balance, day by day.
- **The choices** (`portfolio/choose.py`): which stocks were on the digest's list that
  month, and which had the best record that day.
- **The runs** (`portfolio/run.py`): the digest and seven rules, two periods, five
  amounts of money, nine sets of limits, up to 1,000 random runs each.
- **A page** on the dashboard, Portfolio. `idx portfolio` fills it once a month, after
  the backtest. Nothing about the digest or the live list changed.

```
idx backtest --> backtest.trades --> idx portfolio --> backtest.portfolio_results --> dashboard,
                                          ^            backtest.portfolio_daily       Portfolio page
             prices, IHSG ----------------+
```

## One trade by hand

Rp1,000,000, at most 2 stocks, so each stock gets half: Rp500,000. The share costs
Rp1,000, so 5 lots of 100 cost exactly Rp500,000. The buying fee is 0.2% here, and the
trade's result in the backtest, after all fees, is +10%.

| Day | What happens | Cash | The shares are worth | Balance |
|---|---|---|---|---|
| Mon | The signal, after the close | 1,000,000 | - | 1,000,000 |
| Tue | Buy at the open, closes at 1,010 | 500,000 | 500,000 x 0.998 x 1.01 = 503,990 | 1,003,990 |
| Wed | Closes at 1,020 | 500,000 | 500,000 x 0.998 x 1.02 = 508,980 | 1,008,980 |
| Thu | Sell at the open: 500,000 x 1.10 | 500,000 | 550,000, usable from Friday | 1,050,000 |

`test_one_trade_by_hand` is this table. Three rules keep it realistic:

- Money and places from a sale are free **the next day**. The morning's orders go in
  before you know that the sale worked.
- A buy is at most 5% of what the stock normally trades in a day.
- If one lot costs more than the share of money, the next stock in line is tried.

## Three ways to fool yourself, and what we did

**1. Using today's list for the past.** The list was picked with everything known
today, so of course those stocks did well. We make the list again on the 1st of every
month from trades closed before that day. The first month with any list is September
2025, so the digest's story starts there, not in 2023.

**2. Trusting one lucky trade.** One trade of +30% is not a better record than twenty
of +8%. So we pretend every stock also had 5 average trades:

    score = (sum of the stock's results + 5 x the rule's average) / (trades + 5)

With an average of 0, the lucky stock scores 30 / 6 = 5.0 and the steady one
160 / 25 = 6.4. The steady one goes first. This is called shrinkage.

**3. Being happy with one good line.** The order of buying alone moves the result a
lot. So the same signals are also bought in random order, 1,000 times. "Better than
926 of 1,000" means that 74 random orders ended at least as well. We say "it helps"
only above 990.

## What came out

Rp100 million, at most 10 stocks, 2 new buys a day.

| Since Sep 2025 | Result | Worst fall | Random, middle | Random runs beaten |
|---|---|---|---|---|
| The digest | -4.8% | -39.8% | -25.9% | 92.6% |
| `ma_cross` | +18.5% | -43.6% | +11.7% | 61.5% |
| `donchian` | +7.0% | -53.4% | -1.6% | 60.7% |
| `volume_spike` | -17.8% | -63.0% | -29.4% | 70.4% |
| `volume_spike_calm` | -24.4% | -52.9% | -4.6% | 17.5% |
| `rsi_reversion` | -36.1% | -48.4% | -31.5% | 22.1% |
| `bollinger` | -36.6% | -50.7% | -20.2% | 1.8% |
| `rsi_weak_market` | -38.7% | -51.0% | -29.9% | 1.9% |
| IHSG | -30.9% | -46.3% | | |

| Since 2023 | Result | Worst fall | Random, middle | Random runs beaten |
|---|---|---|---|---|
| `donchian` | +305.2% | -35.2% | +83.5% | 95.1% |
| `ma_cross` | +42.7% | -37.8% | +95.2% | 18.0% |
| `bollinger` | +4.6% | -47.3% | -5.4% | 70.5% |
| `rsi_weak_market` | -1.9% | -49.0% | +7.0% | 24.6% |
| `rsi_reversion` | -60.0% | -66.7% | -50.7% | 10.9% |
| `volume_spike_calm` | -63.9% | -64.0% | -12.5% | 2.4% |
| `volume_spike` | -71.5% | -78.5% | -64.6% | 29.1% |
| IHSG | -21.0% | -46.3% | | |

How to read it:

- **The digest lost a little and beat the index**, with a fall of 40% on the way. The
  small loss is not firm: seven of the nine sets of limits ended with a gain, and all
  nine lie between -11.2% and +30.1%. The verdict uses the limits fixed beforehand, but the honest
  summary is "around zero, and it depends on the limits".
- **Choosing by record is not proven for any portfolio.** Of those that can be judged,
  the digest comes closest, with 92.6%. Most rules cannot be judged at all: fewer than
  half of the stocks they bought had 5 earlier trades.
- **The big number is the least certain one.** `donchian` made +305.2% with the main
  limits and lost 34.3% with 5 stocks and 1 new buy a day. When a small change in the
  limits turns a win into a loss, a few trades carry everything. The rule also fails
  the rule gate.
- **`rsi_weak_market` passes the gate and still lost money here.** Since 2023 it did
  better than the index, since September 2025 worse. Its signals come in bursts of many
  stocks on one day, so with 10 places 70% to 82% of them were skipped. A good average
  over all signals is no use if you cannot buy them all.
- **For the digest the amount of money hardly matters**: -8.7% with Rp10 million, -2.2%
  to -5.0% with more. For a rule carried by a few trades it does: `donchian` made
  +179.3% with Rp25 million and +329.7% with Rp50 million since 2023.

## A mistake the review found

When a stock stops trading for good, the backtest closes the trade at the last price.
That is right for judging a rule. But the first version of the simulator then used that
money for the next buy, **as if you had known that the stock would never trade again**.
For `ma_cross` since 2023, one such stock turned +42.7% into +82.0%.

Now the money stays stuck at the last price and the place stays taken. The lesson: a
saved trade can carry knowledge of the future in *how it ended*, not only in its result.

## Questions they may ask

**1. How do you know there is no look-ahead?**
A test changes everything after one day: results, prices, the index, and it drops the
later signals. Every balance up to that day must stay exactly the same.

**2. How do you know the simulator is right?**
Hand-worked cases in the tests. And once, on the real data, a second and much slower
simulator that values every position on every day: 11 replays, no difference.

**3. Why compare with random picks and not just with the index?**
They answer different questions. The index asks "was this worth the trouble?". Random
picks from the same signals ask "did my choosing add anything?". A strategy can beat
the index with useless choosing.

**4. Why fix the limits before running?**
There are nine combinations. If I had looked first and shown the best, I would have
been choosing luck. The other eight are shown, but the verdict uses the one fixed
beforehand.

**5. Why is it so fast?**
A buy writes its whole future value into one array at once, so nothing is valued again
each day. About 87,000 replays take about 3 minutes on a laptop.

**6. Would you put money in it?**
Not on this evidence. It ended around zero after a fall of 40%, over 15 months only, and
I cannot show that the choosing helps.

## Known limits

- The rules were chosen knowing 2023 to 2026, most of all the two on trial.
- The digest's story covers 15 months, in a market that fell. That is one kind of
  weather only.
- Settings are renewed once a year here, but every month in the live system.
- A signal that could not be bought at the open is not in the saved trades.
- Stocks under special monitoring are included, because their past board is unknown.
- A stock that stopped trading keeps its last price. In real life it may be worth nothing.
- Stock results include dividends; IHSG does not.
- Some delisted stocks have no prices, which flatters rules that buy after a fall.
