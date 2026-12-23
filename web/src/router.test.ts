import { expect, test } from "vitest";
import { href, stockLink } from "./router";

test("an address leaves out the choices that are not made", () => {
  expect(href("/stock", {})).toBe("/stock");
  expect(href("/stock", { ticker: "AAAA", strategy: undefined })).toBe("/stock?ticker=AAAA");
  expect(href("/stock", { ticker: "A&B" })).toBe("/stock?ticker=A%26B");
  expect(stockLink({ ticker: "AAAA", strategy: "donchian" })).toBe(
    "/stock?ticker=AAAA&strategy=donchian",
  );
});
