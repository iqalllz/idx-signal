// The page as HTML text, for each kind of evening. No browser needed.
import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { Details } from "./Board";
import { heldPosition, newSignal, todayPage } from "./samples";
import { TodayPage } from "./TodayPage";
import type { Today } from "./types";

const EVENING = new Date("2026-12-04T12:00:00Z");

function show(changes: Partial<Today> = {}, now = EVENING): string {
  const html = renderToStaticMarkup(<TodayPage page={todayPage(changes)} now={now} />);
  // Drawings out, tags out: what is left is what a reader reads.
  return html.replace(/<svg.*?<\/svg>/gs, "").replace(/<[^>]+>/g, "");
}

test("an ordinary evening", () => {
  const text = show();
  expect(text).toContain("Friday 4 December");
  expect(text).toContain("1 new signal, nothing to sell, 1 position held.");
  expect(text).toContain("IHSG closed at 7,090 on 4 Dec (+0.7%).");
  expect(text).toContain("2 of 4 past trades won. The typical one made 4.0%.");
  expect(text).toContain("or \u221214.0% without the single best trade");
});

test("an evening with nothing at all", () => {
  const text = show({ signals: [], held: [], index: null });
  expect(text).toContain("No new signals, nothing to sell, 0 positions held.");
  expect(text).toContain("No rule fired on this day.");
  expect(text).toContain("Nothing held");
  expect(text).toContain("No trade has finished in the last two weeks.");
});

test("a position due to be sold is counted and comes first", () => {
  const text = show({ to_sell: [heldPosition({ ticker: "DUE1" })] });
  expect(text).toContain("1 to sell, 2 positions held");
  expect(text.indexOf("DUE1")).toBeLessThan(text.indexOf("BBBB"));
});

test("warnings: a late digest, and prices newer than the digest", () => {
  expect(show({ late: true })).toContain("This digest went out late");
  expect(show({ prices_until: "2026-12-07" })).toContain("Prices for 7 Dec are in");
  expect(show()).not.toContain("went out late");
});

test("the index can be a day behind", () => {
  const index = { date: "2026-12-03", close: 7040, change: null };
  expect(show({ index })).toContain("on 3 Dec. The 4 Dec close is not in yet.");
});

test("finished trades: sold, or never bought", () => {
  const trade = { strategy: "donchian", rule: "Breakout", ended: "2026-12-02" };
  const text = show({
    finished: [
      { ...trade, ticker: "SOLD", result: 0.1, not_bought: null },
      { ...trade, ticker: "MISS", result: null, not_bought: "limit up, no fill" },
    ],
  });
  expect(text).toContain("Breakout, 2 Dec+10.0%");
  expect(text).toContain("Not bought: limit up, no fill, 2 Dec");
});

test("missing values never reach the reader", () => {
  const nothing = { last_close: null, record: { returns: [] } };
  const text = show({
    signals: [newSignal({ ...nothing, move: null, days: [], volume_ratio: null })],
    held: [heldPosition({ ...nothing, result: null, days_left: null })],
  });
  expect(text).toContain("no past trades");
  expect(text).not.toMatch(/NaN|null|undefined|Infinity/);
});

test("a record that changed since the digest is explained", () => {
  const text = show({ signals: [newSignal({ quoted: { trades: 20, average: 0.02 } })] });
  expect(text).toContain("The digest said 20 trades with an average of +2.0%");
});

test("the details count the buying day as day 1, and stop when time is up", () => {
  const details = (changes: Parameters<typeof heldPosition>[0]) =>
    renderToStaticMarkup(<Details id="x" position={heldPosition(changes)} />);
  expect(details({ days_left: 20 })).toContain("Volume spike, day 1 of 20.");
  const due = details({ days_left: 0, sold_because: "its time was up" });
  expect(due).toContain("Volume spike. Last close");
  expect(due).toContain("To be sold because its time was up.");
});
