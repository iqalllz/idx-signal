// Where things go on the page: the dots of a record, the lanes of the board.
import { direction } from "./format";
import type { Held } from "./types";

// Every dot strip covers the same range, so two strips can be compared by eye.
// A trade beyond it is drawn at the edge, and the edge then says how far it went.
export const LOWEST = -0.4;
export const HIGHEST = 0.6;

/**
 * Sort returns into `columns` columns; dots in one column are stacked.
 * `zero` is the column where the wins start, so no dot is ever on the zero line.
 */
export function stackDots(returns: number[], columns: number) {
  const range = HIGHEST - LOWEST;
  const zero = Math.round((columns * -LOWEST) / range);
  const stacks = new Map<number, number[]>();
  for (const value of [...returns].sort((a, b) => a - b)) {
    // At least one column away from zero, however small the result is.
    const steps = Math.max(Math.ceil((Math.abs(value) / range) * columns), 1);
    const column =
      value > 0 ? Math.min(zero + steps - 1, columns - 1) : Math.max(zero - steps, 0);
    stacks.set(column, [...(stacks.get(column) ?? []), value]);
  }
  return { zero, stacks };
}

/**
 * The background of a tile: which way, and how far, in three steps. The standard steps
 * fit one trade; an average over a whole year moves less, and needs smaller ones.
 */
export function shade(result: number | null, [some, much] = [0.05, 0.15]): string {
  if (result === null) return "flat";
  const way = direction(result);
  if (way === "flat") return "flat";
  const size = Math.abs(result);
  return `${way}-${size < some! ? 1 : size < much! ? 2 : 3}`;
}

export type Lane = { label: string; spoken: string; positions: Held[] };

/** One lane per number of days left, the most urgent first; best result first. */
export function lanes(toSell: Held[], held: Held[]): Lane[] {
  const best = (a: Held, b: Held) =>
    (b.result ?? -Infinity) - (a.result ?? -Infinity) || a.ticker.localeCompare(b.ticker);
  const byDays = new Map<number | null, Held[]>();
  for (const position of held) {
    const key = position.days_left;
    byDays.set(key, [...(byDays.get(key) ?? []), position]);
  }
  const days = [...byDays.keys()].sort((a, b) => (a ?? Infinity) - (b ?? Infinity));
  const result = days.map((left) => ({
    label: left === null ? "?" : String(left),
    spoken: left === null ? "days left unknown" : `${left} days left`,
    positions: byDays.get(left)!.sort(best),
  }));
  if (toSell.length === 0) return result;
  const due = { label: "Sell", spoken: "due to be sold", positions: [...toSell].sort(best) };
  return [due, ...result];
}
