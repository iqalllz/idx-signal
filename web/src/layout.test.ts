import { expect, test } from "vitest";
import { lanes, shade, stackDots } from "./layout";
import { heldPosition } from "./samples";

test("losses are left of zero, wins right, and none is lost", () => {
  const { zero, stacks } = stackDots([-0.9, -0.1, 0, 0.0001, 0.3, 5], 50);
  expect(zero).toBe(20);
  const placed = [...stacks].flatMap(([column, stack]) => stack.map((value) => ({ column, value })));
  expect(placed).toHaveLength(6);
  for (const { column, value } of placed) expect(column >= zero).toBe(value > 0);
});

test("trades beyond the scale are drawn at the edge", () => {
  const { stacks } = stackDots([-0.9, 5], 50);
  expect([...stacks.keys()]).toEqual([0, 49]);
});

test("equal results are stacked", () => {
  expect(stackDots([0.1, 0.1, 0.1], 50).stacks.size).toBe(1);
});

test("a tile gets darker the further it moved", () => {
  expect([0.01, 0.05, 0.15].map((result) => shade(result))).toEqual(["gain-1", "gain-2", "gain-3"]);
  expect(shade(-0.2)).toBe("loss-3");
  expect([0.0001, null].map((result) => shade(result))).toEqual(["flat", "flat"]);
});

test("lanes: due first, then the fewest days left, unknown last", () => {
  const board = lanes(
    [heldPosition({ ticker: "DUE1" })],
    [
      heldPosition({ ticker: "LATE", days_left: 20 }),
      heldPosition({ ticker: "NONE", days_left: null, result: null }),
      heldPosition({ ticker: "SOO1", days_left: 9, result: -0.1 }),
      heldPosition({ ticker: "SOO2", days_left: 9, result: 0.1 }),
    ],
  );
  expect(board.map((lane) => lane.label)).toEqual(["Sell", "9", "20", "?"]);
  expect(board[1]!.positions.map((position) => position.ticker)).toEqual(["SOO2", "SOO1"]);
});
