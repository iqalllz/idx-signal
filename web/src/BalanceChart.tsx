import { type PointerEvent, useState } from "react";
import { fullDate } from "./format";
import { monthMarks, roundSteps } from "./scale";
import type { Balances } from "./types";
import { useWidth } from "./useWidth";

const HEIGHT = 300;
const AXIS = 44;

const money = (value: number) => `Rp${value.toFixed(1)}m`;

/** The balance per day, against IHSG and against buying by chance. */
export function BalanceChart({ lines, start }: { lines: Balances; start: number }) {
  const [ref, full] = useWidth<HTMLDivElement>();
  const [pointed, setPointed] = useState<number | null>(null);
  const { days, best, low, high, ihsg } = lines;
  const last = days.length - 1;
  if (last < 1) return <p>There are no daily balances for this choice.</p>;

  const width = full - AXIS;
  const values = [...best, ...low, ...high, ...ihsg.filter((value) => value !== null), start];
  const bottom = Math.min(...values);
  const top = Math.max(...values);
  const x = (index: number) => (index / last) * width;
  const y = (value: number) => 6 + (HEIGHT - 12) * (1 - (value - bottom) / (top - bottom || 1));
  const path = (row: (number | null)[]) =>
    row.flatMap((value, index) => (value === null ? [] : [`${x(index)},${y(value)}`]));

  const point = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const index = Math.round(((event.clientX - box.left) / width) * last);
    setPointed(Math.min(Math.max(index, 0), last));
  };
  const at = pointed ?? last;
  const index = ihsg[at];

  return (
    <div className="stock-chart">
      <p className="reading">
        <strong>{fullDate(days[at]!)}</strong> best record first {money(best[at]!)}, IHSG{" "}
        {index == null ? "n/a" : money(index)}, by chance {money(low[at]!)} to {money(high[at]!)}
      </p>
      <div className="chart" ref={ref}>
        <svg
          height={HEIGHT + 22}
          viewBox={`0 0 ${full} ${HEIGHT + 22}`}
          role="img"
          aria-label={`${money(start)} became ${money(best[last]!)}`}
          onPointerMove={point}
          onPointerDown={point}
          onPointerLeave={() => setPointed(null)}
        >
          {roundSteps(bottom, top, 5).map((value) => (
            <g key={value}>
              <line className="rule" x1={0} x2={width} y1={y(value)} y2={y(value)} />
              <text x={full} y={y(value) + 4} textAnchor="end">
                {value.toLocaleString("en-US")}
              </text>
            </g>
          ))}
          {monthMarks(days, Math.floor(width / 70)).map((mark) => (
            <text key={mark.index} x={x(mark.index)} y={HEIGHT + 17}>
              {mark.label}
            </text>
          ))}
          <polygon className="luck" points={[...path(high), ...path(low).reverse()].join(" ")} />
          <line className="zero" x1={0} x2={width} y1={y(start)} y2={y(start)} />
          <polyline className="ihsg-line" points={path(ihsg).join(" ")} />
          <polyline className="price-line" points={path(best).join(" ")} />
          {pointed !== null && (
            <line className="zero" x1={x(pointed)} x2={x(pointed)} y1={0} y2={HEIGHT} />
          )}
        </svg>
      </div>
      <ul className="legend">
        <li className="live">Best record first</li>
        <li className="ihsg">IHSG</li>
        <li className="band">9 of 10 runs that chose by chance</li>
      </ul>
    </div>
  );
}
