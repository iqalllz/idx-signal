// Invented positions for the tests. Never put real signals here: the repo is public.
import type { Held, Signal, Today } from "./types";

const record = {
  returns: [-0.5, -0.02, 0.1, 0.8],
  won: 2,
  typical: 0.04,
  average: 0.095,
  without_best: -0.14,
};

const position = {
  ticker: "AAAA",
  strategy: "volume_spike",
  rule: "Volume spike",
  name: "Alpha",
  last_close: 500,
  thin: false,
  record,
  quoted: null,
};

export function heldPosition(changes: Partial<Held> = {}): Held {
  return { ...position, result: 0.02, max_days: 20, days_left: 12, sold_because: null, ...changes };
}

export function newSignal(changes: Partial<Signal> = {}): Signal {
  return {
    ...position,
    why: "Volume was 5.1 times its 20-day average and the price closed up.",
    volume_ratio: 5.1,
    move: 0.09,
    days: [
      { date: "2026-12-03", close: 480, volume: 1000 },
      { date: "2026-12-04", close: 500, volume: 5100 },
    ],
    ...changes,
  };
}

export function todayPage(changes: Partial<Today> = {}): Today {
  return {
    day: "2026-12-04",
    next_open: "2026-12-07T09:00:00+07:00",
    late: false,
    prices_until: "2026-12-04",
    index: { date: "2026-12-04", close: 7090, change: 0.007 },
    signals: [newSignal()],
    to_sell: [],
    held: [heldPosition({ ticker: "BBBB" })],
    finished: [],
    ...changes,
  };
}
