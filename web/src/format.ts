// Numbers and dates as words. No React here, so every function is easy to test.

const MINUS = "\u2212"; // a real minus sign: as wide as the plus

/** 0.021 -> "+2.1%". A tiny move is "0.0%", without a sign that means nothing. */
export function percent(value: number, signed = true): string {
  const digits = (Math.abs(value) * 100).toFixed(1);
  if (digits === "0.0") return "0.0%";
  const sign = value < 0 ? MINUS : "+";
  return `${signed ? sign : ""}${digits}%`;
}

export function rupiah(value: number): string {
  return `Rp${Math.round(value).toLocaleString("en-US")}`;
}

/** 96_150_698 -> "Rp96.2m": the exact rupiah would suggest too much precision. */
export function millions(value: number): string {
  return `Rp${(value / 1e6).toFixed(1)}m`;
}

/** 0.4286 -> "43%" */
export function share(part: number): string {
  return `${Math.round(part * 100)}%`;
}

/** Which way a result went, judged as it is shown: 0.0% is neither. */
export function direction(value: number): "gain" | "loss" | "flat" {
  if (percent(value) === "0.0%") return "flat";
  return value > 0 ? "gain" : "loss";
}

/** "made 2.1%", "lost 1.3%" or "broke even", for use in a sentence. */
export function outcome(value: number): string {
  const way = direction(value);
  if (way === "flat") return "broke even";
  return `${way === "gain" ? "made" : "lost"} ${percent(value, false)}`;
}

const DAYS = "Sunday Monday Tuesday Wednesday Thursday Friday Saturday".split(" ");
const MONTHS =
  "January February March April May June July August September October November December".split(" ");

// The names are written out here because browsers disagree ("Sep" or "Sept").
// UTC on both sides: a plain date must not move to the day before in another zone.
function parts(date: string) {
  const day = new Date(`${date}T00:00:00Z`);
  return {
    weekday: DAYS[day.getUTCDay()]!,
    number: day.getUTCDate(),
    month: MONTHS[day.getUTCMonth()]!,
  };
}

/** "Tuesday 22 December" */
export function longDate(date: string): string {
  const { weekday, number, month } = parts(date);
  return `${weekday} ${number} ${month}`;
}

/** "22 Dec 2026" */
export function fullDate(date: string): string {
  return `${shortDate(date)} ${date.slice(0, 4)}`;
}

/** "Sep 2025" */
export function monthYear(date: string): string {
  return fullDate(date).split(" ").slice(1).join(" ");
}

/** "22 Dec" */
export function shortDate(date: string): string {
  const { number, month } = parts(date);
  return `${number} ${month.slice(0, 3)}`;
}

export function count(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** When the rule buys, or that this moment has already passed. */
export function buyingAt(nextOpen: string, now: Date): string {
  const day = longDate(nextOpen.slice(0, 10));
  const time = nextOpen.slice(11, 16);
  return now >= new Date(nextOpen)
    ? `The rule buys at the open of ${day}, which has passed.`
    : `The rule buys at the open: ${day}, ${time} Jakarta time.`;
}
