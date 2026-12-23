import { expect, test } from "vitest";
import { dayIndex, monthMarks, monthsBefore, roundSteps } from "./scale";

test("the price axis has round numbers inside the range", () => {
  expect(roundSteps(187, 742)).toEqual([200, 400, 600]);
  expect(roundSteps(0.11, 0.42)).toEqual([0.2, 0.3, 0.4]);
  // A stock whose price never moved still gets one label.
  expect(roundSteps(50, 50)).toEqual([50]);
});

test("dates stand at the first trading day of a month", () => {
  const days = ["2026-10-30", "2026-11-02", "2026-11-03", "2026-12-01"];
  expect(monthMarks(days, 5)).toEqual([
    { index: 1, label: "Nov" },
    { index: 3, label: "Dec" },
  ]);
  expect(monthMarks(days, 1)).toHaveLength(1);
  // Over two years the year is needed too.
  expect(monthMarks(["2025-12-30", "2026-01-02"], 5)[0]!.label).toBe("Jan 26");
  expect(monthMarks([], 5)).toEqual([]);
});

test("a date between trading days takes the next one", () => {
  expect(dayIndex(["2026-12-04", "2026-12-07"], "2026-12-05")).toBe(1);
  expect(dayIndex(["2026-12-04"], "2026-12-05")).toBe(-1);
});

test("months back", () => {
  expect(monthsBefore("2026-12-22", 3)).toBe("2026-09-22");
  expect(monthsBefore("2026-02-10", 6)).toBe("2025-08-10");
});
