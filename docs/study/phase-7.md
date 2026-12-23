# Phase 7 study guide: the website in React

Written for you, the owner, to read before an interview. Checked against the code on
23 Dec 2026.

## What we built

The dashboard again, as a website in React and TypeScript, because Streamlit decides too
much about how a page looks. It has the same five pages, plus two new things: a search
box for stocks on every page, and a list of all stocks. It is made to run on Cloudflare
behind a login, updated by the evening job. **It goes online when you have done the steps
in `docs/setup/website.md`.** The Streamlit app stays as it is.

The sentence to be able to say: "Python calculates everything and writes JSON files;
React only draws them. So the browser never gets a database token, and the old and the
new pages cannot disagree, because they use the same queries."

```
MotherDuck       --> web/export_data.py --> web/public/data/*.json --> React in the browser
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
- **Router**: the part that looks at the address and decides which page to show.
- **Single-page app**: one HTML file for all addresses. Links change the address and the
  content, without loading everything again.
- **Vite**: runs the site while you develop, and builds the small files to publish.

## The files, in reading order

Python, in `web/export/`. Each page has its own module:

| File | What it does |
|---|---|
| `web/export_data.py` | The command. Writes every file into a new folder, then swaps the folders |
| `source.py` | Opens the laptop file, or copies the tables from MotherDuck |
| `convert.py` | Small sums and conversions that more than one page needs |
| `today.py`, `stocks.py`, `strategies.py`, `portfolio.py`, `live.py` | One page each |

What they write:

| File | How many | What is in it |
|---|---|---|
| `today.json`, `strategies.json`, `portfolio.json`, `live.json` | 1 each | One page |
| `stocks.json` | 1 | Every stock in one line, for the list and the search |
| `stock/BBCA.json` | 1 per stock | Its prices, rules, past trades and live signals |
| `balance/...json` | 1 per choice on the Portfolio page | The lines of its chart |

React, in `web/src/`:

| File | What it does |
|---|---|
| `types.ts` | The shape of the data files, for TypeScript |
| `App.tsx` | The bar on top, the page for the address, and what shows when a file fails |
| `router.tsx` | Links and addresses, without reloading |
| `data.ts` | Loads a file once and keeps it |
| `SearchBox.tsx`, `findStocks.ts` | The search, and the order of what it finds |
| `TodayPage.tsx`, `NewSignal.tsx`, `Board.tsx`, `PriceChart.tsx` | Today |
| `StockPage.tsx`, `StockList.tsx`, `StockChart.tsx`, `SignalPanel.tsx` | Stocks |
| `StrategiesPage.tsx` | Strategies |
| `PortfolioPage.tsx`, `BalanceChart.tsx` | Portfolio |
| `LivePage.tsx` | Live |
| `Record.tsx`, `Choice.tsx` | Pieces that several pages use |
| `layout.ts`, `scale.ts`, `format.ts` | Only arithmetic and words, no React |
| `styles.css`, `pages.css` | All colours, sizes and spacing |

## The choices, and why

- **Files, not an API.** The data changes once a day. A server that asks the database on
  every visit would cost compute, need a token, and could fail in the evening.
- **One file per stock.** All prices together are 55 MB. One stock is about 75 KB, or
  18 KB after compression, so a phone loads only what you look at.
- **The sums stay in Python.** `records.py` and `rules.py` are tested already. The same
  sum in two languages would one day give two answers.
- **`null`, never `NaN`.** Pandas uses NaN for "missing", but NaN is not valid JSON and
  would stop the page. `json.dumps(allow_nan=False)` fails in Python instead, where we
  see it.
- **Copy first, then ask.** The export asks for each stock separately. Over the internet
  that would be a thousand slow trips, so the tables are copied into memory once.
- **Swap the folder at the end.** If the export fails halfway, the old files stay whole.
- **Every choice is in the address.** `/portfolio?portfolio=digest&money=50` can be
  shared, and the back button works. They are the same addresses as in Streamlit.
- **No router, chart or design library.** The router is one short file and the charts
  are plain SVG. You can explain every line.
- **The board.** Every held position has a deadline, so tiles are grouped by the trading
  days left. A list of 37 lines hides that; the board shows it at once.
- **Colour is never the only sign.** Results also have a plus or minus, and wins are
  always right of the zero line.
- **The stock list is by ticker.** A ranking would read as advice.

## Tricks worth knowing

**Transitions.** When you follow a link, the next page may still need its file. React's
`useTransition` keeps the old page on screen until the new one is ready, so there is no
empty flash. `use(promise)` in `data.ts` is what tells React to wait.

**The order of the search.** Exact ticker first, then tickers that start with what you
typed, then names with a word that starts with it, then the rest. It is a plain function
(`findStocks.ts`), so it is tested without a browser.

**`grid-auto-flow: dense`.** When you open a tile on Today, its details need the full
width, directly under that row. They come right after the tile in the HTML, so the Tab
key goes there next. Normally that would push the rest of the row below the details.
`dense` tells the grid to fill gaps with later tiles, so the row stays complete.

## Putting it online

The data changes once a day, so nothing has to be computed when somebody opens a page.
The evening job writes the files, builds the site and uploads both to Cloudflare. There
is no server that can fall asleep, and no database password on the web.

```
evening job -> digest sent -> export (Python) -> build (Vite) -> upload (wrangler)
visitor -> Cloudflare Access (login) -> our Worker (checks again) -> file
```

| File | What it does |
|---|---|
| `web/worker/index.ts` | The lock: runs for every request, before any file is handed out |
| `web/wrangler.jsonc` | The settings, such as `run_worker_first`: ask the lock first |
| `.github/workflows/publish-site.yml` | Export, build, upload; called by `daily.yml` |
| `docs/setup/website.md` | The steps to do once in Cloudflare |

**Words.** A *JWT* is a short text with a signature: "this visitor logged in, for this
site, until this time". Cloudflare signs it with a private key. Everyone can check it
with the public key, but nobody else can make one.

**Closed unless proven open.** Cloudflare Access already stops strangers, so why check
again? Because Access is a switch on a web page. If it is off, forgotten or set for the
wrong address, the files would be public and nothing would tell us. The Worker turns
that around: without its two settings it refuses everyone, and without a valid JWT it
refuses that visitor.

**The switch for the data.** The variable `PUBLISH_DATA` is off at first. The site is
then uploaded without numbers, so the login can be tested with nothing to lose.

**A public log.** The repository is public, so its logs are too. The upload tool prints
the site's address and every file name. Its output goes to a file on the machine, and
the log only says whether it worked, with the error code if not.

**Why not read the share?** The Streamlit app reads a read-only share, which follows the
database after about five minutes. The upload starts seconds after the last write, so it
would publish the day before. It reads the owner's database instead, and only reads.

## Questions they may ask

**1. Why React, when Streamlit worked?**
Control over the phone layout and the touch behaviour. The price is a second language
and a build step. For an internal tool I would stay with Streamlit.

**2. How do you know that both dashboards show the same numbers?**
They call the same functions in `queries.py`, `records.py` and `rules.py`. The tests
check the exported files against a tiny database with known answers.

**3. What does the browser get to see?**
Only the JSON files. No token, no database address. But the files themselves are
private, so every request has to pass a login first (see "Putting it online").

**4. How do you test it without a browser?**
The logic is in plain functions. For the pages, React writes the HTML as text, and the
tests read that text for each state: nothing new, a sold trade, a rule under test,
missing values.

**5. How do you know that the types match the files?**
Today only by hand: `types.ts` and `web/export/` have to be changed together. TypeScript
trusts what `fetch` returns. A shared schema would close that gap.

**6. Why write your own router?**
Five addresses need little: read the address, change it, and listen to the back button.
With nested pages or many developers I would take a known library.

**7. What would break first if this grew?**
The export writes every stock again each time, about half a minute for 975 stocks. With
far more data I would write only the stocks that changed.

**8. Why Cloudflare, and not a server with an API?**
The data changes once a day and is the same for every visitor. Files are then simpler,
faster and free, and there is less to break into. I would add a server when visitors
save something or ask questions I cannot prepare.

**9. How does the Worker know that a login is real?**
It checks four things in the JWT: the signature (with Cloudflare's public key), who
signed it, that it is meant for this site, and that it has not expired. The tests try
each one with a wrong value, and also a note without any signature.

**10. What if the upload fails?**
The digest is already out, because the upload is a job of its own that runs afterwards.
The site keeps the day before, and Telegram gets a message.

## Known limits

- The site is updated a few minutes after the digest is sent. A link opened at once can
  still show the day before; the page says which day it is.
- If the rules on trial fail in the evening job, the site is not updated either, until a
  later run succeeds.
- The login depends on Cloudflare. The lock in the Worker checks its answer, but if
  somebody gets into an allowed mailbox, they get in.
- A new digest does not appear in a page that is already open; reload it.
