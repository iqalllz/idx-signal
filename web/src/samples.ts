// Invented positions for the tests. Never put real signals here: the repo is public.
import type {
  Balances,
  Held,
  Live,
  LiveSignal,
  Outcome,
  PortfolioFile,
  Signal,
  Stock,
  StockEntry,
  StockRule,
  Strategies,
  Strategy,
  Today,
  TrialRule,
} from "./types";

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

export function liveSignal(changes: Partial<LiveSignal> = {}): LiveSignal {
  return {
    status: "open",
    fired: "2026-12-01",
    why: "Volume was 5.1 times its 20-day average and the price closed up.",
    exit_rule: "Sell after 20 trading days.",
    no_stop: true,
    bought: "2026-12-02",
    bought_at: 470,
    sold: null,
    sold_at: null,
    result: 0.064,
    days_left: 18,
    max_days: 20,
    sold_because: null,
    not_bought: null,
    thin: false,
    share_of_day: 0.002,
    quoted: null,
    ...changes,
  };
}

export function stockRule(changes: Partial<StockRule> = {}): StockRule {
  return {
    strategy: "volume_spike",
    name: "Volume spike",
    what: "Buys after a day of unusually heavy trading that closes up.",
    status: "May send signals",
    sends: true,
    trades: [
      { bought: "2026-11-30", bought_at: 440, sold: "2026-12-01", sold_at: 470, result: 0.064 },
    ],
    record,
    checks: [
      { passed: true, words: "The average trade made money", decides: true },
      { passed: false, words: "Still makes money without its best trade", decides: false },
    ],
    numbers: { worst_fall: 0.4, days_in_market: 24.4, ihsg: -0.217 },
    signals: [liveSignal()],
    ...changes,
  };
}

export function stockPage(changes: Partial<Stock> = {}): Stock {
  return {
    ticker: "AAAA",
    name: "Alpha",
    board: "Utama",
    special: false,
    delisted: false,
    board_unknown: false,
    change: 0.042,
    days: [
      ["2026-11-30", 440, 460, 430, 450, 1000],
      ["2026-12-01", 455, 480, 450, 470, 5100],
      ["2026-12-02", 470, 475, 460, 465, 1200],
      ["2026-12-03", 465, 482, 465, 480, 900],
      ["2026-12-04", null, null, null, 500, 0],
    ],
    first_rule: "volume_spike",
    rules: [
      stockRule(),
      stockRule({
        strategy: "donchian",
        name: "Breakout",
        status: null,
        sends: false,
        trades: [],
        record: { returns: [] },
        checks: [],
        numbers: null,
        signals: [],
      }),
    ],
    ...changes,
  };
}

export function stockEntry(changes: Partial<StockEntry> = {}): StockEntry {
  return {
    ticker: "AAAA",
    name: "Alpha",
    close: 500,
    change: 0.042,
    last_day: "2026-12-04",
    delisted: false,
    rules: 1,
    live: null,
    ...changes,
  };
}

export function strategy(changes: Partial<Strategy> = {}): Strategy {
  return {
    strategy: "volume_spike",
    name: "Volume spike",
    what: "Buys after a day of unusually heavy trading that closes up.",
    tested: 50,
    enough_trades: 30,
    passed: 20,
    sends: 20,
    makes_money: true,
    luck: { low: 5, high: 12 },
    verdict: "above",
    gate: null,
    trades: 1200,
    win_rate: 0.39,
    typical: -0.023,
    average: 0.006,
    years: [
      { year: 2025, trades: 700, average: 0.076 },
      { year: 2026, trades: 500, average: -0.057 },
    ],
    carried: [
      { year: 2025, good: 0.04, poor: 0.07 },
      { year: 2026, good: -0.01, poor: -0.06 },
    ],
    settings: [
      { year: "2026", key: "x=3,h=20" },
      { year: "live", key: "x=2,h=20" },
    ],
    combinations: 12,
    ...changes,
  };
}

export function strategiesPage(changes: Partial<Strategies> = {}): Strategies {
  return {
    consistent: true,
    min_trades: 15,
    min_record: 5,
    min_group: 30,
    repeats: 20,
    rules: [
      strategy(),
      strategy({
        strategy: "donchian",
        name: "Breakout",
        enough_trades: 0,
        passed: 0,
        sends: 0,
        luck: null,
        verdict: "none",
        carried: [],
      }),
    ],
    coverage: { until: "2026-12-04", stocks: 90, delisted: 1, without_prices: 3, board_unknown: 8 },
    ...changes,
  };
}

export function outcome(changes: Partial<Outcome> = {}): Outcome {
  return {
    money: 100_000_000,
    became: 93_249_000,
    worst_fall: 0.398,
    ihsg: 68_400_000,
    ihsg_worst_fall: 0.4,
    random: 72_900_000,
    runs: 1000,
    beaten: 923,
    verdict: "no better than random",
    bought: 148,
    win_rate: 0.42,
    skipped: 0.84,
    ...changes,
  };
}

export function portfolioFile(result: Partial<Outcome> = {}, onTrial = false): PortfolioFile {
  const limits = [{ stocks: 10, per_day: 2, became: 93_249_000, main: true }];
  const period = { id: "since_digest", start: "2025-09-01", end: "2026-12-04", limits };
  return {
    max_stocks: 10,
    max_per_day: 2,
    main_money: 100_000_000,
    portfolios: [
      {
        id: "digest",
        name: "The digest",
        what: "The signals the digest would have sent.",
        on_trial: false,
        periods: [
          { ...period, amounts: [outcome({ money: 10_000_000 }), outcome(result)] },
        ],
      },
      {
        id: "volume_spike",
        name: "Volume spike",
        what: "Buys after a day of unusually heavy trading that closes up.",
        on_trial: onTrial,
        periods: [
          { ...period, id: "since_2023", start: "2023-01-02", amounts: [outcome()] },
          { ...period, amounts: [outcome({ became: 120_000_000 })] },
        ],
      },
    ],
  };
}

export const balances: Balances = {
  days: ["2025-09-01", "2025-10-01", "2026-12-04"],
  best: [100, 104.2, 93.249],
  low: [100, 95, 55.9],
  high: [100, 120, 96.7],
  ihsg: [100, null, 68.4],
};

export function trialRule(changes: Partial<TrialRule> = {}): TrialRule {
  return {
    name: "New rule",
    also_sent: false,
    signals: 12,
    held: 8,
    closed: 4,
    win_rate: 0.5,
    average: 0.01,
    per_day: 0.008,
    ihsg: 0.002,
    ...changes,
  };
}

export function livePage(changes: Partial<Live> = {}): Live {
  return {
    needed: 10,
    counts: { sent: 5, waiting: 1, not_filled: 1, held: 2, closed: 1 },
    due: { waiting: 0, days: 11 },
    rules: [
      {
        name: "Volume spike",
        closed: 1,
        win_rate: 1,
        average: 0.03,
        quoted_win_rate: 0.43,
        quoted_average: 0.061,
        enough: false,
        returns: [0.03],
      },
    ],
    held: [0.02, -0.03],
    closed: [
      {
        ticker: "CCCC",
        strategy: "volume_spike",
        rule: "Volume spike",
        sold: "2026-12-03",
        result: 0.03,
      },
    ],
    trial: null,
    ...changes,
  };
}
