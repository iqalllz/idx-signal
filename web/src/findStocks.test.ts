import { expect, test } from "vitest";
import { findStocks } from "./findStocks";
import { stockEntry } from "./samples";

const stocks = [
  stockEntry({ ticker: "ABNK", name: "Something" }),
  stockEntry({ ticker: "BANK", name: "Alpha Syariah" }),
  stockEntry({ ticker: "XYZA", name: "Bank Delta" }),
  stockEntry({ ticker: "BANX", name: "Beta" }),
  stockEntry({ ticker: "WXYZ", name: "Urbank Epsilon" }),
];
const find = (typed: string, limit?: number) =>
  findStocks(stocks, typed, limit).map((stock) => stock.ticker);

test("the likeliest stock comes first", () => {
  // exact ticker, name with that word, then a name that has it inside a word
  expect(find("bank")).toEqual(["BANK", "XYZA", "WXYZ"]);
  expect(find(" BAN ")).toEqual(["BANK", "BANX", "XYZA", "WXYZ"]);
  expect(find("ban", 2)).toHaveLength(2);
});

test("nothing typed or nothing found gives an empty list", () => {
  expect(find("  ")).toEqual([]);
  expect(find("qqq")).toEqual([]);
});
