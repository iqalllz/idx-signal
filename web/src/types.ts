// The shapes of the data files. web/export/ writes them, one module per page: keep
// both sides equal. Returns are fractions: 0.021 means +2.1%. Dates are "2026-12-22".

/** Past trades of one rule on one stock. Without trades only `returns` is there. */
export type PastTrades = {
  returns: number[];
  won?: number;
  typical?: number; // the median
  average?: number;
  worst?: number;
  without_best?: number | null; // the average once the best trade is removed
};

// --- today.json ---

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
export type TodayFile = Today | { day: null };

// --- stocks.json: every stock in one line, for the list and the search box ---

export type StockEntry = {
  ticker: string;
  name: string;
  close: number | null;
  change: number | null;
  last_day: string | null;
  delisted: boolean;
  rules: number; // how many rules may send signals for it
  live: "new" | "sell" | "held" | null;
};

// --- stock/BBCA.json ---

/** date, open, high, low, close, volume */
export type Bar = [string, number | null, number | null, number | null, number, number];

export type Trade = {
  bought: string;
  bought_at: number;
  sold: string;
  sold_at: number;
  result: number;
};

export type LiveSignal = {
  status: "signalled" | "open" | "exit_signalled" | "closed" | "not_filled";
  fired: string;
  why: string;
  exit_rule: string;
  no_stop: boolean;
  bought: string | null;
  bought_at: number | null;
  sold: string | null;
  sold_at: number | null;
  result: number | null; // final when closed, else so far and before fees
  days_left: number | null;
  max_days: number;
  sold_because: string | null;
  not_bought: string | null;
  thin: boolean;
  share_of_day: number | null; // the backtest's position against a normal day
  quoted: { trades: number; win_rate: number | null; average: number | null } | null;
};

export type StockRule = {
  strategy: string;
  name: string;
  what: string;
  status: string | null;
  sends: boolean;
  trades: Trade[];
  record: PastTrades;
  checks: { passed: boolean; words: string; decides: boolean }[];
  numbers: {
    worst_fall: number | null;
    days_in_market: number | null; // in percent, 0 to 100
    ihsg: number | null;
  } | null;
  signals: LiveSignal[]; // newest first
};

export type Stock = {
  ticker: string;
  name: string;
  board: string | null;
  special: boolean;
  delisted: boolean;
  board_unknown: boolean;
  change: number | null;
  days: Bar[];
  first_rule: string | null;
  rules: StockRule[];
};

// --- strategies.json ---

export type Strategy = {
  strategy: string;
  name: string;
  what: string;
  tested: number;
  enough_trades: number;
  passed: number;
  sends: number;
  makes_money: boolean;
  luck: { low: number; high: number } | null;
  verdict: "above" | "inside" | "below" | "unknown" | "none";
  gate: { passed: boolean; reason: string | null; on_trial: boolean } | null;
  trades: number;
  win_rate: number | null;
  typical: number | null;
  average: number | null;
  years: { year: number; trades: number; average: number }[];
  carried: { year: number; good: number; poor: number }[];
  settings: { year: string; key: string }[];
  combinations: number | null;
};

export type Strategies = {
  consistent: boolean;
  min_trades: number;
  min_record: number;
  min_group: number;
  repeats: number | null;
  rules: Strategy[];
  coverage: {
    until: string;
    stocks: number;
    delisted: number;
    without_prices: number;
    board_unknown: number;
  } | null;
};

// --- portfolio.json, and balance/digest-since_digest-100.json ---

export type Outcome = {
  money: number;
  became: number;
  worst_fall: number;
  ihsg: number | null;
  ihsg_worst_fall: number | null;
  random: number;
  runs: number;
  beaten: number | null; // how many random runs ended lower
  verdict: "helps" | "no better than random" | "too little history";
  bought: number;
  win_rate: number | null;
  skipped: number;
};

export type Period = {
  id: string;
  start: string;
  end: string;
  amounts: Outcome[];
  limits: { stocks: number; per_day: number; became: number; main: boolean }[];
};

export type Portfolio = {
  id: string;
  name: string;
  what: string;
  on_trial: boolean;
  periods: Period[];
};

export type PortfolioFile =
  | { portfolios: [] }
  | { max_stocks: number; max_per_day: number; main_money: number; portfolios: Portfolio[] };

/** Million rupiah per day. */
export type Balances = {
  days: string[];
  best: number[];
  low: number[];
  high: number[];
  ihsg: (number | null)[];
};

// --- live.json ---

export type TrialRule = {
  name: string;
  also_sent: boolean;
  signals: number;
  held: number;
  closed: number;
  win_rate: number | null;
  average: number | null;
  per_day: number | null;
  ihsg: number | null;
};

export type Live = {
  needed: number;
  counts: { sent: number; waiting: number; not_filled: number; held: number; closed: number };
  due: { waiting: number; days: number | null };
  rules: {
    name: string;
    closed: number;
    win_rate: number;
    average: number;
    quoted_win_rate: number | null;
    quoted_average: number | null;
    enough: boolean;
    returns: number[];
  }[];
  held: number[];
  closed: { ticker: string; strategy: string; rule: string; sold: string; result: number }[];
  trial: { since: string; needed: number; rules: TrialRule[]; sent: TrialRule[] } | null;
};
