import { direction, fullDate, percent, rupiah, shortDate } from "./format";
import type { LiveSignal } from "./types";

/** What the backtest puts into each trade; rules.POSITION_IDR in the dashboard. */
const POSITION = "Rp10 million";

/** One live signal in a few words, for a list. */
export function signalLine(signal: LiveSignal): string {
  switch (signal.status) {
    case "signalled":
      return "Waiting for the next open";
    case "open":
      return "Held, before fees";
    case "exit_signalled":
      return "To be sold, before fees";
    case "closed":
      return signal.sold ? `Sold ${shortDate(signal.sold)}, after fees` : "Sold, after fees";
    case "not_filled":
      return `Not bought: ${signal.not_bought}`;
  }
}

function title(signal: LiveSignal): string {
  const { status, days_left, max_days } = signal;
  if (status === "signalled") return "New signal";
  if (status === "closed") return "Sold";
  if (status === "not_filled") return "Not bought";
  if (status === "exit_signalled") return "To be sold";
  // The day of the buy is day 1.
  return days_left !== null && days_left > 0
    ? `Held, day ${max_days - days_left + 1} of ${max_days}`
    : "Held";
}

/** One block per trading day the rule may hold: filled days are over. */
function DayBlocks({ left, total }: { left: number; total: number }) {
  return (
    <div className="day-blocks" aria-hidden="true">
      {Array.from({ length: total }, (_, day) => (
        <span key={day} className={day <= total - left ? "over" : ""} />
      ))}
    </div>
  );
}

/** The newest live signal: where it stands, why it fired, what happens next. */
export function SignalPanel({ signal, close }: { signal: LiveSignal; close?: number }) {
  const { status, result, why, bought, bought_at, sold, sold_at, days_left } = signal;
  const waiting = status === "signalled";
  const holding = status === "open" || status === "exit_signalled";
  return (
    <section className="signal-panel" aria-labelledby="signal">
      <div className="top">
        <h2 id="signal">{title(signal)}</h2>
        {result !== null && !waiting && (
          <span className={`price ${direction(result)}`}>{percent(result)}</span>
        )}
      </div>
      {status === "open" && days_left !== null && (
        <DayBlocks left={days_left} total={signal.max_days} />
      )}
      <dl>
        <dt>Fired</dt>
        <dd>
          {fullDate(signal.fired)}. {why}
        </dd>
        {waiting && (
          <>
            <dt>Buy</dt>
            <dd>At the next open.{close !== undefined && ` Last close ${rupiah(close)}.`}</dd>
          </>
        )}
        {bought && bought_at !== null && (
          <>
            <dt>Bought</dt>
            <dd>
              {fullDate(bought)} at {rupiah(bought_at)}
            </dd>
          </>
        )}
        {status === "closed" && sold && (
          <>
            <dt>Sold</dt>
            <dd>
              {fullDate(sold)}
              {sold_at !== null && ` at ${rupiah(sold_at)}`}
              {signal.sold_because && `, because ${signal.sold_because}`}
            </dd>
          </>
        )}
        {status === "not_filled" && (
          <>
            <dt>Why not</dt>
            <dd>{signal.not_bought}</dd>
          </>
        )}
        {(waiting || status === "open") && signal.exit_rule && (
          <>
            <dt>Exit</dt>
            <dd>
              {signal.exit_rule}
              {signal.no_stop && " There is no stop-loss: a fall does not end it."}
            </dd>
          </>
        )}
        {status === "exit_signalled" && (
          <>
            <dt>Exit</dt>
            <dd>
              As soon as it can be sold
              {signal.sold_because && `, because ${signal.sold_because}`}.
            </dd>
          </>
        )}
        {waiting && signal.share_of_day !== null && (
          <>
            <dt>Size</dt>
            <dd>
              {signal.thin ? "Thinly" : "Well"} traded. The backtest's {POSITION} is{" "}
              {percent(signal.share_of_day, false)} of a normal day's trading.
            </dd>
          </>
        )}
      </dl>
      {holding && <p className="note">The result so far is before fees.</p>}
    </section>
  );
}
