// Arithmetic for the charts: round numbers for the price axis, months for the dates.
import { shortDate } from "./format";

/** About `count` round numbers between low and high: 100, 150, 200. */
export function roundSteps(low: number, high: number, count = 4): number[] {
  const rough = (high - low) / count;
  if (!(rough > 0)) return [low];
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((n) => n * power).find((n) => n >= rough)!;
  const steps: number[] = [];
  for (let n = Math.ceil(low / step); n * step <= high; n++) {
    steps.push(Number((n * step).toPrecision(12))); // 0.30000000000000004 -> 0.3
  }
  return steps;
}

/** Up to `count` dates to write under a chart: the first day shown of a month. */
export function monthMarks(days: string[], count: number): { index: number; label: string }[] {
  const starts = days
    .map((day, index) => ({ day, index }))
    .filter(({ day, index }) => index > 0 && day.slice(0, 7) !== days[index - 1]!.slice(0, 7));
  const every = Math.max(Math.ceil(starts.length / count), 1);
  const years = days.length > 0 && days[0]!.slice(0, 4) !== days.at(-1)!.slice(0, 4);
  return starts
    .filter((_, n) => n % every === 0)
    .map(({ day, index }) => {
      const month = shortDate(day).split(" ")[1]!;
      return { index, label: years ? `${month} ${day.slice(2, 4)}` : month };
    });
}

/** The index of the first day on or after `date`; -1 when there is none. */
export function dayIndex(days: string[], date: string): number {
  return days.findIndex((day) => day >= date);
}

/** The date `months` months before `date`. */
export function monthsBefore(date: string, months: number): string {
  const day = new Date(`${date}T00:00:00Z`);
  day.setUTCMonth(day.getUTCMonth() - months);
  return day.toISOString().slice(0, 10);
}
