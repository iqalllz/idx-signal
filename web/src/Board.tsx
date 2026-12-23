import { Fragment, useState } from "react";
import { percent, rupiah } from "./format";
import { lanes, shade } from "./layout";
import { Link, stockLink } from "./router";
import { Record } from "./Record";
import type { Held } from "./types";

/** What opens under a tile. */
export function Details({ position, id }: { position: Held; id: string }) {
  const { ticker, name, rule, last_close, thin, days_left, max_days, sold_because } = position;
  // The day of the buy is day 1. Once the time is up there is no day to count.
  const counting = days_left !== null && days_left > 0;
  const day = counting ? `, day ${max_days - days_left + 1} of ${max_days}` : "";
  return (
    <div className="details" id={id}>
      <h3>{name || ticker}</h3>
      <p>
        {rule}
        {day}.{last_close !== null && ` Last close ${rupiah(last_close)}.`}
        {thin && " Thinly traded."}
        {sold_because && ` To be sold because ${sold_because}.`}
      </p>
      <Record record={position.record} quoted={position.quoted} />
      <p>
        <Link to={stockLink(position)}>Open {ticker}</Link>
      </p>
    </div>
  );
}

/** Every held position as a tile, in lanes by the days the rule has left. */
export function Board({ toSell, held }: { toSell: Held[]; held: Held[] }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <>
      <p className="axis" aria-hidden="true">
        Days left
      </p>
      <div className="board">
        {lanes(toSell, held).map((lane) => (
          <div className="lane" key={lane.label} role="group" aria-label={lane.spoken}>
            <span className="left" aria-hidden="true">
              {lane.label}
            </span>
            <div className="tiles">
              {lane.positions.map((position) => {
                // Two rules can hold the same stock, so the ticker alone is not enough.
                const key = `${position.ticker}-${position.strategy}`;
                const isOpen = open === key;
                return (
                  <Fragment key={key}>
                    <button
                      type="button"
                      className={`tile ${shade(position.result)}`}
                      aria-expanded={isOpen}
                      aria-controls={isOpen ? `details-${key}` : undefined}
                      onClick={() => setOpen(isOpen ? null : key)}
                    >
                      {position.ticker}
                      <span>{position.result === null ? "n/a" : percent(position.result)}</span>
                    </button>
                    {/* Right after its tile, so Tab goes there next. The grid
                        (styles.css, `dense`) moves later tiles up beside the open one. */}
                    {isOpen && <Details position={position} id={`details-${key}`} />}
                  </Fragment>
                );
              })}
            </div>
          </div>
        ))}
      </div>
    </>
  );
}
