# Dashboard redesign: understand a signal, not just see it

Date: 2026-12-10. Builds on `2026-12-09-phase-5b-dashboard-design.md`; where
this document is silent, that one rules. The owner approved the direction from
a mock-up on 2026-12-10.

## Intent

The owner asked for a dashboard that looks much better and is more useful. The
reader taps a digest line on a phone in the evening and wants to know: why did
this fire, what does the rule do next, and how far can I trust its record?

## What was weak

- **The average hides the risk.** Digest and app quote the mean past return. In
  the backtest up to 4 Dec 2026, 143 of the 211 pairs that may signal have a
  losing *typical* (median) trade, and 103 have no profit left once their
  single best trade is removed.
- Today: near-identical grey lines; trades that just closed vanish.
- Stock: no volume on the chart, although almost every live pair is a volume
  rule; a year of candles is thinner than a phone's pixels; dragging the chart
  blocks scrolling the page; no search once a stock is open.
- Live vs backtest: a cut-off table of "n/a" until trades close.
- Strategies: definitions first, results as text.
- All pages: the page links hide behind `>>` on a phone, and `/today` opens
  with a "Page not found" box, because Streamlit ignores the URL path of the
  default page.

## Goals

- Every signal shows **why it fired**, what the rule does next, and **every past
  trade** (one dot each), with typical next to average.
- Honest while the live record is thin: say "too early" and say when the first
  result is due.
- Phone first, and a desktop layout that uses the width. Light and dark.
- Unchanged: deep links, read-only share, owner check, hidden error details,
  query cache, disclaimer on every page.

## Non-goals

No change to the pipeline, strategies, signals or dbt models. No new package.
No ranking of signals (that would read as advice). No business profiles
(phase 6).

## Approaches

- **A. Streamlit and Plotly, a theme, and a few small SVG drawings. Picked:** no
  new package, and every line can be studied.
- B. Theme only: less code, but bulky cards, and no dots without one Plotly
  chart per card, which is slow on a phone.
- C. Leave Streamlit: most freedom, but the private login and the hosting would
  have to be rebuilt.

## Decisions

- **The app may now derive display facts** (owner approved; phase 5b said "no new
  computations"): why a signal fired, the typical trade, the average without
  the best trade. It still decides nothing about fills, fees or qualification.
- **`rules.py`** holds each rule in words. It copies the exit sentences and the
  longest holding time from the strategy classes (importing the package would
  pull dbt into the cloud install). Tests compare every parameter set of every
  strategy with the real classes, and check the "why" numbers against the days
  on which the real strategy fires.
- **`records.py`** holds the arithmetic on a list of past returns; **`drawings.py`**
  the SVG; **`charts.py`** the one Plotly chart; **`queries.py`** all SQL.
- **The dots are the latest backtest; the digest quoted an earlier copy.** After a
  monthly run they can differ. The card then also says what the digest quoted.
- **One set of chart colours for light and dark.** Streamlit cannot say reliably
  which theme is on at first load, so the colours were picked to pass contrast
  and colour-blind checks on both backgrounds. Text uses the theme's colour.
- **Side of the zero line and direction of a trade line repeat what colour says.**
- **Candles up to 6 months, a line beyond.** Range buttons are Streamlit controls,
  so the price axis refits. The chart does not capture drags: the page scrolls.
- **One rule at a time on Stock.** Without `strategy` in the link, the app picks
  the rule with the newest live signal, else one that may signal, else the one
  with the most trades.
- **"Luck range"** = the fewest to the most qualifying stocks over the 20
  random-date repeats in `backtest.chance_baseline`.
- **A missing IHSG close** (the newest row can be NULL for a while) falls back to
  the last known close, with its date.
- **`/today`** is a real page; a hidden default page at `/` runs the same script.

## Testing

As in phase 5b (fixture queries, pure functions, AppTest pages), plus the
comparison with the real strategy classes. Then every page is looked at at
phone and desktop width, light and dark, on a thin and a fuller live record.

## Addition, later on 2026-12-10

The owner asked for two more things on Strategies, after a check of the signal itself:
the average return **per year**, and **whether a good record carries over** to the next
year. The app answers the second per rule from the data, with no fixed verdict in the
text, because the answer differs per rule and can change each month. Fixed choices: at
least 5 earlier trades to judge a stock, at least 30 trades per group to count a year.
Changing the qualification rule itself is out of scope here.
