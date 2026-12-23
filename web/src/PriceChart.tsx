import { type PointerEvent, useState } from "react";
import { rupiah, shortDate } from "./format";
import type { Signal } from "./types";
import { useWidth } from "./useWidth";

const PRICE = 84; // height of the price line, in pixels
const GAP = 14;
const VOLUME = 74; // height of the tallest volume bar
const BOTTOM = PRICE + GAP + VOLUME;

function shares(volume: number): string {
  if (volume >= 1e6) return `${(volume / 1e6).toFixed(1)} million shares`;
  return `${volume.toLocaleString("en-US")} shares`;
}

/** Price above, volume below, for the same days. The last bar is the signal day. */
export function PriceChart({ signal }: { signal: Signal }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [pointed, setPointed] = useState<number | null>(null);
  const { days, volume_ratio } = signal;
  const first = days[0];
  const last = days.at(-1);
  if (!first || !last) return null;

  const step = width / days.length;
  const closes = days.map((day) => day.close);
  const low = Math.min(...closes);
  const high = Math.max(...closes);
  const busiest = Math.max(...days.map((day) => day.volume), 1);
  const x = (index: number) => (index + 0.5) * step;
  // `|| 1`: a price that never moved would divide by zero.
  const y = (close: number) => 4 + (PRICE - 8) * (1 - (close - low) / (high - low || 1));

  const point = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const index = Math.floor(((event.clientX - box.left) / box.width) * days.length);
    setPointed(Math.min(Math.max(index, 0), days.length - 1));
  };
  const shown = pointed === null ? undefined : days[pointed];

  return (
    <div className="chart" ref={ref}>
      <svg
        height={BOTTOM + 20}
        viewBox={`0 0 ${width} ${BOTTOM + 20}`}
        role="img"
        aria-label={`Close and volume, ${shortDate(first.date)} to ${shortDate(last.date)}`}
        onPointerMove={point}
        onPointerDown={point}
        onPointerLeave={() => setPointed(null)}
      >
        {days.map((day, index) => {
          const height = Math.max((day.volume / busiest) * VOLUME, 1);
          return (
            <rect
              key={day.date}
              className={day === last ? "bar signal-day" : "bar"}
              x={index * step + 1}
              y={BOTTOM - height}
              width={Math.max(step - 2, 1)}
              height={height}
            />
          );
        })}
        <polyline
          className="price-line"
          points={days.map((day, index) => `${x(index)},${y(day.close)}`).join(" ")}
        />
        <circle className="signal-day" cx={x(days.length - 1)} cy={y(last.close)} r={4} />
        {pointed !== null && (
          <line className="zero" x1={x(pointed)} x2={x(pointed)} y1={0} y2={BOTTOM} />
        )}
        {volume_ratio !== null && (
          <text className="strong" x={width - step - 6} y={BOTTOM - VOLUME + 10} textAnchor="end">
            {volume_ratio.toFixed(1)}× usual volume
          </text>
        )}
        <text x={0} y={BOTTOM + 16}>
          {shortDate(first.date)}
        </text>
        <text x={width} y={BOTTOM + 16} textAnchor="end">
          {shortDate(last.date)}
        </text>
      </svg>
      <p className="reading">
        {shown
          ? `${shortDate(shown.date)}: closed at ${rupiah(shown.close)}, ${shares(shown.volume)}`
          : `Close and daily volume, last ${days.length} trading days`}
      </p>
    </div>
  );
}
