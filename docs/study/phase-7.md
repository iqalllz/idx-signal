# Phase 7 study guide: the Today page in React

Written for you, the owner, to read before an interview. Checked against the code on
23 Dec 2026.

## What we built

The Today page again, in React and TypeScript, because Streamlit decides too much about
how a page looks. It runs on your laptop only. **It is not online yet**, and the
Streamlit app stays as it is, with all its pages.

The sentence to be able to say: "Python calculates everything and writes one JSON file;
React only draws it. So the browser never gets a database token, and the old and the new
page cannot disagree, because they use the same queries."

```
MotherDuck share --> web/export_data.py --> today.json --> React page in the browser
                     (same queries and
                      sums as Streamlit)
```

## Words you need

- **TypeScript**: JavaScript with types. `ticker: string` means that a number there is
  an error before the page ever runs.
- **Component**: a function that takes data and returns a piece of the page. `<Board>`
  is one. Its inputs are called **props**.
- **State**: what a component remembers between two drawings, such as which tile is
  open. `useState` gives the value and a function to change it. Changing it makes React
  draw that component again.
- **Vite**: runs the page while you develop, and builds the small files to publish.

## The files, in reading order

| File | What it does |
|---|---|
| `web/export_data.py` | Python. Reads the data, does the sums, writes `today.json` |
| `web/src/types.ts` | The shape of that file, for TypeScript |
| `web/src/main.tsx` | Starts React |
| `web/src/App.tsx` | Loads the file; shows "loading", "failed" or the page |
| `web/src/TodayPage.tsx` | The page: the day, the new signals, the held ones, the finished ones |
| `web/src/NewSignal.tsx` | One new signal |
| `web/src/PriceChart.tsx` | Price line and volume bars, with a reading under your finger |
| `web/src/Record.tsx` | The dots, and the record in words |
| `web/src/Board.tsx` | The tiles, and what opens under one |
| `web/src/layout.ts` | Where dots and tiles go. Only arithmetic, no React |
| `web/src/format.ts` | Numbers and dates as words |
| `web/src/styles.css` | All colours, sizes and spacing |

## The choices, and why

- **A file, not an API.** The data changes once a day. A server that asks the database
  on every visit would cost compute, need a token, and could fail in the evening.
- **The sums stay in Python.** `records.py` and `rules.py` are tested already. The same
  sum in two languages would one day give two answers.
- **`null`, never `NaN`.** Pandas uses NaN for "missing", but NaN is not valid JSON and
  would stop the page. `json.dumps(allow_nan=False)` fails in Python instead, where we
  see it.
- **No chart library.** The two drawings are a few dozen lines of SVG each. A library
  would be larger than the page.
- **The board.** Every held position has a deadline, so tiles are grouped by the trading
  days left. A list of 37 lines hides that; the board shows it at once.
- **Colour is never the only sign.** Each tile also has its plus or minus, and wins are
  always right of the zero line.

## One trick worth knowing: `grid-auto-flow: dense`

When you open a tile, its details need the full width, directly under that row. The
details come right after the tile in the HTML, so the Tab key goes there next. Normally
that would push the rest of the row below the details. `dense` tells the grid to fill
gaps with later tiles, so the row stays complete. No measuring in JavaScript.

## Questions they may ask

**1. Why React, when Streamlit worked?**
Control over the phone layout and the touch behaviour. The price is a second language
and a build step. For an internal tool I would stay with Streamlit.

**2. How do you know that both pages show the same numbers?**
They call the same functions in `queries.py`, `records.py` and `rules.py`. The tests
check the exported file against a tiny database with known answers.

**3. What does the browser get to see?**
Only `today.json`. No token, no database address. But the file itself is private, so
the site needs a login before it goes online.

**4. How do you test it without a browser?**
The logic is in plain functions. For the page, React writes the HTML as text, and the
tests read that text for each kind of evening: nothing new, a late digest, missing
values.

**5. How do you know that the types match the file?**
Today only by hand: `types.ts` and `export_data.py` have to be changed together.
TypeScript trusts what `fetch` returns. A shared schema would close that gap.

## Known limits

- Not online: hosting, a login and a step in the evening job are still to do.
- Only the Today page. The others open in Streamlit.
- The file is as new as the last time the export ran.
- A new digest does not appear in a page that is already open; reload it.
