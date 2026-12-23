import { outcome, percent } from "./format";
import { HIGHEST, LOWEST, stackDots } from "./layout";
import type { PastTrades, Position } from "./types";
import { useWidth } from "./useWidth";

const STEP = 8.5; // pixels between two dots in a stack
const RADIUS = 3.6;

/** Every past trade as one dot: losses left of the zero line, wins right. */
export function DotStrip({ returns }: { returns: number[] }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const columns = Math.floor(width / 9);
  const step = width / columns;
  const { zero, stacks } = stackDots(returns, columns);
  const tallest = Math.max(...[...stacks.values()].map((stack) => stack.length));
  const floor = tallest * STEP + 6;
  const zeroAt = zero * step;
  const worst = Math.min(...returns);
  const best = Math.max(...returns);
  return (
    <div className="strip" ref={ref}>
      <svg
        height={floor + 20}
        viewBox={`0 0 ${width} ${floor + 20}`}
        role="img"
        aria-label={`Past trades from ${percent(worst)} to ${percent(best)}`}
      >
        <line x1={0} x2={width} y1={floor} y2={floor} className="rule" />
        <line x1={zeroAt} x2={zeroAt} y1={0} y2={floor + 5} className="zero" />
        {[...stacks].flatMap(([column, stack]) =>
          stack.map((value, level) => (
            <circle
              key={`${column}-${level}`}
              className={value > 0 ? "win" : "lost"}
              cx={(column + 0.5) * step}
              cy={floor - 6 - level * STEP}
              r={RADIUS}
            >
              <title>{percent(value)}</title>
            </circle>
          )),
        )}
        <text x={0} y={floor + 17}>
          {worst < LOWEST ? `worst ${percent(worst)}` : "\u221240%"}
        </text>
        <text x={zeroAt} y={floor + 17} textAnchor="middle">
          0
        </text>
        <text x={width} y={floor + 17} textAnchor="end">
          {best > HIGHEST ? `best ${percent(best)}` : "+60%"}
        </text>
      </svg>
    </div>
  );
}

/** "10 of 23 past trades won. The typical one lost 1.3%..." */
export function recordWords({ returns, won, typical, average, without_best }: PastTrades) {
  if (typical === undefined || average === undefined) return null;
  return (
    <>
      <strong>
        {won} of {returns.length} past trades won.
      </strong>{" "}
      The typical one {outcome(typical)}. The average is {percent(average)}
      {without_best != null && `, or ${percent(without_best)} without the single best trade`}.
    </>
  );
}

type RecordProps = { record: PastTrades; quoted?: Position["quoted"] };

/** How far a signal can be trusted: the dots, then the same thing in words. */
export function Record({ record, quoted }: RecordProps) {
  if (record.returns.length === 0) return <p>This rule has no past trades on this stock.</p>;
  return (
    <div className="record">
      <DotStrip returns={record.returns} />
      <p>{recordWords(record)}</p>
      {quoted && (
        <p className="note">
          The digest said {quoted.trades} trades with an average of {percent(quoted.average)}, from
          the backtest at that time.
        </p>
      )}
    </div>
  );
}
