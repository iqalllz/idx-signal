import { expect, test } from "vitest";
import { buyingAt, count, direction, longDate, outcome, percent, rupiah, shortDate } from "./format";

test("percentages have one decimal and a sign", () => {
  expect(percent(0.0213)).toBe("+2.1%");
  expect(percent(-0.0135)).toBe("\u22121.4%");
  expect(percent(0.021, false)).toBe("2.1%");
});

test("a move too small to show has no sign and no direction", () => {
  expect(percent(-0.0004)).toBe("0.0%");
  expect(direction(-0.0004)).toBe("flat");
  expect(outcome(0)).toBe("broke even");
});

test("outcomes read as part of a sentence", () => {
  expect(outcome(0.021)).toBe("made 2.1%");
  expect(outcome(-0.021)).toBe("lost 2.1%");
});

test("dates do not depend on the time zone of the reader", () => {
  expect(longDate("2026-12-22")).toBe("Tuesday 22 December");
  expect(shortDate("2026-09-01")).toBe("1 Sep");
});

test("money and counts", () => {
  expect(rupiah(8575)).toBe("Rp8,575");
  expect(count(1, "new signal")).toBe("1 new signal");
  expect(count(0, "new signal")).toBe("0 new signals");
});

test("the page says so once the open has passed", () => {
  const open = "2026-12-23T09:00:00+07:00"; // 02:00 UTC
  expect(buyingAt(open, new Date("2026-12-23T01:59:00Z"))).toBe(
    "The rule buys at the open: Wednesday 23 December, 09:00 Jakarta time.",
  );
  expect(buyingAt(open, new Date("2026-12-23T02:00:00Z"))).toContain("which has passed");
});
