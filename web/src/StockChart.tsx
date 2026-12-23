import { type PointerEvent, useState } from "react";
import { direction, fullDate, percent, rupiah } from "./format";
import { dayIndex, monthMarks, monthsBefore, roundSteps } from "./scale";
import type { Bar, StockRule } from "./types";
import { useWidth } from "./useWidth";

const PRICE = 260; // height of the price part, in pixels
const GAP = 16;
const VOLUME = 60;
const BOTTOM = PRICE + GAP + VOLUME;
const AXIS = 52; // room for the prices on the right

const RANGES = [
  { name: "3 months", months: 3 },
  { name: "6 months", months: 6 },
  { name: "1 year", months: 12 },
  { name: "All", months: null },
];

// Narrower than this a candle is only a smudge, so the closes become a line.
const CANDLE = 4;

type Line = { key: string; kind: string; from: number; to: number; start: number; end: number };

/** Bars, candles or a line, with every trade of the rule drawn from buy to sell. */
export function StockChart({ days, rule }: { days: Bar[]; rule?: StockRule }) {
  const [ref, full] = useWidth<HTMLDivElement>();
  const [months, setMonths] = useState<number | null>(3);
  const [pointed, setPointed] = useState<number | null>(null);

  // Counted back from the stock's own last day: one that stopped trading still shows.
  const from = months === null ? "" : monthsBefore(days.at(-1)![0], months);
  const shown = days.filter(([date]) => date >= from);
  const dates = shown.map(([date]) => date);
  const last = shown.length - 1;

  // --- the trades that fall inside the range ---
  const lines: Line[] = [];
  const add = (key: string, kind: string, bought: string, start: number, sold: string | null, end: number) => {
    const first = dayIndex(dates, bought);
    if (bought < dates[0]! || first < 0) return;
    const until = sold === null ? last : dayIndex(dates, sold);
    lines.push({ key, kind, from: first, to: until < 0 ? last : until, start, end });
  };
  for (const { bought, bought_at, sold, sold_at, result } of rule?.trades ?? []) {
    add(`past-${bought}`, result > 0 ? "win" : "lost", bought, bought_at, sold, sold_at);
  }
  for (const { bought, bought_at, sold, sold_at } of rule?.signals ?? []) {
    if (bought && bought_at !== null) {
      add(`live-${bought}`, "live", bought, bought_at, sold, sold_at ?? shown[last]![4]);
    }
  }
  const fired = new Set(rule?.signals.map((signal) => signal.fired));

  // --- scales ---
  const width = full - AXIS;
  const step = width / shown.length;
  const candles = step >= CANDLE;
  const prices = shown.flatMap(([, , high, low, close]) =>
    candles ? [high ?? close, low ?? close, close] : [close],
  );
  const all = [...prices, ...lines.flatMap(({ start, end }) => [start, end])];
  const low = Math.min(...all);
  const high = Math.max(...all);
  const busiest = Math.max(...shown.map((bar) => bar[5]), 1);
  const x = (index: number) => (index + 0.5) * step;
  const y = (price: number) => 6 + (PRICE - 12) * (1 - (price - low) / (high - low || 1));

  const point = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const index = Math.floor((event.clientX - box.left) / step);
    setPointed(Math.min(Math.max(index, 0), last));
  };
  const bar = pointed === null ? undefined : shown[pointed];
  const before = pointed ? shown[pointed - 1] : undefined;
  const move = bar && before ? bar[4] / before[4] - 1 : null;

  return (
    <div className="stock-chart">
      <div className="choice" role="group" aria-label="Range">
        {RANGES.map((range) => (
          <button
            key={range.name}
            type="button"
            aria-pressed={range.months === months}
            onClick={() => {
              setMonths(range.months);
              setPointed(null);
            }}
          >
            {range.name}
          </button>
        ))}
      </div>
      <p className="reading" aria-live="off">
        {bar ? (
          <>
            <strong>{fullDate(bar[0])}</strong> closed at {rupiah(bar[4])}{" "}
            {move !== null && <span className={direction(move)}>{percent(move)}</span>},{" "}
            {(bar[5] / 1e6).toFixed(1)} million shares
          </>
        ) : (
          `${fullDate(dates[0]!)} to ${fullDate(dates[last]!)}`
        )}
      </p>
      <div className="chart" ref={ref}>
        <svg
          height={BOTTOM + 22}
          viewBox={`0 0 ${full} ${BOTTOM + 22}`}
          role="img"
          aria-label={`Price from ${rupiah(shown[0]![4])} to ${rupiah(shown[last]![4])}, with ${lines.length} trades`}
          onPointerMove={point}
          onPointerDown={point}
          onPointerLeave={() => setPointed(null)}
        >
          {roundSteps(low, high).map((price) => (
            <g key={price}>
              <line className="rule" x1={0} x2={width} y1={y(price)} y2={y(price)} />
              <text x={full} y={y(price) + 4} textAnchor="end">
                {price.toLocaleString("en-US")}
              </text>
            </g>
          ))}
          {monthMarks(dates, Math.floor(width / 70)).map(({ index, label }) => (
            <text key={index} x={index * step} y={BOTTOM + 17}>
              {label}
            </text>
          ))}
          {shown.map(([date, , , , , volume], index) => {
            const height = Math.max((volume / busiest) * VOLUME, 1);
            return (
              <rect
                key={date}
                className={fired.has(date) ? "signal-day" : "bar-volume"}
                x={index * step + step * 0.12}
                y={BOTTOM - height}
                width={Math.max(step * 0.76, 0.7)}
                height={height}
              />
            );
          })}
          {candles ? (
            shown.map(([date, open, top, bottom, close], index) => {
              const start = open ?? close;
              // Hollow: closed higher than it opened. Filled: closed lower.
              const body = Math.max(Math.abs(y(start) - y(close)), 1);
              return (
                <g key={date} className={close >= start ? "candle up" : "candle"}>
                  <line x1={x(index)} x2={x(index)} y1={y(top ?? close)} y2={y(bottom ?? close)} />
                  <rect
                    x={x(index) - step * 0.32}
                    y={Math.min(y(start), y(close))}
                    width={step * 0.64}
                    height={body}
                  />
                </g>
              );
            })
          ) : (
            <polyline
              className="close-line"
              points={shown.map((one, index) => `${x(index)},${y(one[4])}`).join(" ")}
            />
          )}
          {lines.map(({ key, kind, from: first, to, start, end }) => (
            <g key={key} className={`trade ${kind}`}>
              <line x1={x(first)} y1={y(start)} x2={x(to)} y2={y(end)} />
              <circle cx={x(first)} cy={y(start)} r={3.5} />
              <circle cx={x(to)} cy={y(end)} r={3.5} />
            </g>
          ))}
          {pointed !== null && (
            <line className="zero" x1={x(pointed)} x2={x(pointed)} y1={0} y2={BOTTOM} />
          )}
        </svg>
      </div>
      <ul className="legend">
        <li className="win">Past trade, won</li>
        <li className="lost">Past trade, lost</li>
        <li className="live">Live trade</li>
      </ul>
    </div>
  );
}
