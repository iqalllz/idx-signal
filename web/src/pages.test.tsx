// The Stock, Strategies, Portfolio and Live pages, each in its different states.
import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { LiveView } from "./LivePage";
import { choose, PortfolioView } from "./PortfolioPage";
import { readerText } from "./readerText";
import {
  balances,
  livePage,
  liveSignal,
  portfolioFile,
  stockEntry,
  stockPage,
  stockRule,
  strategiesPage,
  strategy,
  trialRule,
} from "./samples";
import { StockList } from "./StockList";
import { StockView } from "./StockPage";
import { StrategiesView } from "./StrategiesPage";
import type { LiveSignal, Outcome, Stock } from "./types";

// --- Stock ---

const stock = (changes: Partial<Stock> = {}, wanted: string | null = null) =>
  readerText(<StockView stock={stockPage(changes)} wanted={wanted} />);
const signal = (changes: Partial<LiveSignal>) =>
  stock({ rules: [stockRule({ signals: [liveSignal(changes)] })] });

test("a stock opens on its first rule, or on the one in the address", () => {
  expect(stock()).toContain("2 of 4 past trades won.");
  expect(stock()).toContain("Largest fall from a peak −40.0%. Held the stock 24% of the time.");
  expect(stock({}, "donchian")).toContain("This rule made no trades on this stock");
  expect(stock({}, "no_such_rule")).toContain("2 of 4 past trades won.");
});

test("the newest live signal says where it stands", () => {
  // Bought with 20 days to go, 18 left: this is the third day.
  expect(signal({})).toContain("Held, day 3 of 20 +6.4%");
  expect(signal({})).toContain("There is no stop-loss");
  const waiting = signal({ status: "signalled", bought: null, bought_at: null, result: null });
  expect(waiting).toContain("New signal");
  expect(waiting).toContain("At the next open. Last close Rp500.");
  expect(waiting).toContain("Rp10 million is 0.2% of a normal day's trading.");
  const due = signal({ status: "exit_signalled", sold_because: "it was held for 20 days" });
  expect(due).toContain("As soon as it can be sold, because it was held for 20 days.");
  const sold = signal({ status: "closed", sold: "2026-12-04", sold_at: 500 });
  expect(sold).toContain("4 Dec 2026 at Rp500");
  expect(sold).not.toContain("before fees");
  const missed = signal({
    status: "not_filled",
    bought: null,
    bought_at: null,
    result: null,
    not_bought: "it opened at its price limit",
  });
  expect(missed).toContain("Not bought");
  expect(missed).toContain("it opened at its price limit");
});

test("a stock with warnings, and one without prices or rules", () => {
  expect(stock({ special: true, board_unknown: true })).toContain("never sends signals");
  const empty = stock({ days: [], rules: [], first_rule: null, change: null, delisted: true });
  expect(empty).toContain("Delisted");
  expect(empty).toContain("There are no prices for this stock.");
  expect(empty).toContain("No rule has been tested on this stock.");
});

test("the list shows live stocks first, or everything when none is live", () => {
  const stocks = [
    stockEntry({ live: "held" }),
    stockEntry({ ticker: "BBBB", rules: 0, close: null, change: null }),
  ];
  const live = readerText(<StockList stocks={stocks} show={null} />);
  expect(live).toContain("Live now (1) May send signals (1) All stocks (2)");
  expect(live).not.toContain("BBBB");
  expect(readerText(<StockList stocks={stocks} show="all" />)).toContain("No prices");
  expect(readerText(<StockList stocks={[stocks[1]!]} show={null} />)).toContain("BBBB");
});

// --- Strategies ---

test("each rule says whether it beats luck and why it sends or not", () => {
  const text = readerText(<StrategiesView page={strategiesPage()} />);
  expect(text).toContain("1 of the 2 rules found more good stocks than luck would.");
  expect(text).toContain("Sends signals for 20 stocks.");
  expect(text).toContain("Sends no signals: no stock reached 15 trades.");
  expect(text).toContain("1 of 2 years"); // good did better in 2026 only
  expect(text).toContain("Cannot tell");
});

test("a rule under test, a failed rule test, and a run that is not finished", () => {
  const rules = [
    strategy({ sends: 0, gate: { passed: true, reason: null, on_trial: true } }),
    strategy({
      strategy: "other",
      sends: 0,
      makes_money: false,
      gate: { passed: false, reason: "it lost money in 2026", on_trial: false },
    }),
  ];
  const page = strategiesPage({ rules, consistent: false, coverage: null });
  const text = readerText(<StrategiesView page={page} />);
  expect(text).toContain("Under test: sends no signals yet.");
  expect(text).toContain("it loses money over all stocks together");
  expect(text).toContain("failed, it lost money in 2026.");
  expect(text).toContain("The backtest is being updated");
  const none = strategiesPage({ rules: [] });
  expect(readerText(<StrategiesView page={none} />)).toContain("no backtest results yet");
});

// --- Portfolio ---

function portfolio(address = "", result: Partial<Outcome> = {}, onTrial = false): string {
  const file = portfolioFile(result, onTrial);
  const shown = choose(file, new URLSearchParams(address))!;
  return readerText(<PortfolioView file={file} shown={shown} lines={balances} />);
}

test("the portfolio page answers in plain words", () => {
  const text = portfolio();
  expect(text).toContain("Rp100m became Rp93.2m");
  expect(text).toContain("if you had followed the digest since Sep 2025");
  expect(text).toContain("Did it make money? No");
  expect(text).toContain("Did it do better than IHSG? Yes");
  expect(text).toContain("Did choosing by record help? No Better than 923 of 1,000 runs");
  expect(portfolio("", { verdict: "too little history" })).toContain("Too little history");
  expect(portfolio("", { ihsg: null })).toContain("Not known");
});

test("the choices come from the address, and wrong ones are ignored", () => {
  expect(portfolio("portfolio=volume_spike")).toContain("Rp100m became Rp120.0m");
  expect(portfolio("portfolio=volume_spike&period=since_2023")).toContain("since Jan 2023");
  expect(portfolio("money=10")).toContain("Rp10m became");
  expect(portfolio("portfolio=x&period=y&money=z")).toContain("Rp100m became Rp93.2m");
  expect(portfolio("portfolio=volume_spike", {}, true)).toContain("looks better than it is");
  expect(choose({ portfolios: [] }, new URLSearchParams())).toBeNull();
});

// --- Live ---

test("before the first sale it is too early to say", () => {
  const counts = { sent: 3, waiting: 1, not_filled: 0, held: 2, closed: 0 };
  const page = livePage({ counts, rules: [], closed: [] });
  const text = readerText(<LiveView page={page} />);
  expect(text).toContain("Too early to say if it works");
  expect(text).toContain("sold within 11 trading days at the latest.");
  expect(text).toContain("1 of 2 held are up");
});

test("live results stand next to what was promised", () => {
  const text = readerText(<LiveView page={livePage()} />);
  expect(text).toContain("1 live trade sold so far, 2 still held.");
  expect(text).toContain("Too few to judge: 1 of 10 trades sold.");
  expect(text).toContain("Average trade +3.0% +6.1%");
  expect(text).toContain("CCCC");
});

test("rules under test are only judged with enough sales", () => {
  const trial = { since: "2026-12-01", needed: 10, rules: [trialRule()], sent: [] };
  const early = readerText(<LiveView page={livePage({ trial })} />);
  expect(early).toContain("Too early to say: 4 of 10 sold.");
  const enough = { ...trial, rules: [trialRule({ closed: 20 })], sent: [trialRule({ name: "Old" })] };
  const late = readerText(<LiveView page={livePage({ trial: enough })} />);
  expect(late).toContain("Won 50%. The average trade made 1.0%");
  expect(late).toContain("Old, 4 sold, average +1.0%");
});

test("links go to addresses that can be shared", () => {
  const html = renderToStaticMarkup(<LiveView page={livePage()} />);
  expect(html).toContain('href="/stock?ticker=CCCC&amp;strategy=volume_spike"');
});
