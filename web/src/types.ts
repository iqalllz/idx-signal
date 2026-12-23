// The shape of today.json. web/export_data.py writes it; keep the two equal.
// Returns are fractions: 0.021 means +2.1%. Dates are "2026-12-22".

/** Past trades of one rule on one stock. Without trades only `returns` is there. */
export type PastTrades = {
  returns: number[];
  won?: number;
  typical?: number; // the median
  average?: number;
  without_best?: number | null; // the average once the best trade is removed
};

export type Position = {
  ticker: string;
  strategy: string; // the code name, used in links
  rule: string; // the name to show
  name: string;
  last_close: number | null;
  thin: boolean;
  record: PastTrades;
  /** What the digest quoted, only when the newest backtest says something else. */
  quoted: { trades: number; average: number } | null;
};

export type Day = { date: string; close: number; volume: number };

export type Signal = Position & {
  why: string;
  volume_ratio: number | null;
  move: number | null;
  days: Day[];
};

export type Held = Position & {
  result: number | null;
  max_days: number;
  days_left: number | null;
  sold_because: string | null; // only when it is due to be sold
};

export type Finished = {
  ticker: string;
  strategy: string;
  rule: string;
  ended: string;
  result: number | null;
  not_bought: string | null;
};

export type Today = {
  day: string;
  next_open: string; // with its time zone, "2026-12-23T09:00:00+07:00"
  late: boolean;
  prices_until: string | null;
  index: { date: string; close: number; change: number | null } | null;
  signals: Signal[];
  to_sell: Held[];
  held: Held[];
  finished: Finished[];
};

/** Before the first digest there is no day, and nothing else either. */
export type Page = Today | { day: null };
