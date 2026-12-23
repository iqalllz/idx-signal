import { Board } from "./Board";
import { buyingAt, count, direction, longDate, percent, shortDate } from "./format";
import { useData } from "./data";
import { NewSignal } from "./NewSignal";
import { Link, stockLink } from "./router";
import type { Finished, Held, Today, TodayFile } from "./types";

function indexLine({ index, day }: Today): string | null {
  if (!index) return null;
  const close = Math.round(index.close).toLocaleString("en-US");
  const change = index.change === null ? "" : ` (${percent(index.change)})`;
  const line = `IHSG closed at ${close} on ${shortDate(index.date)}${change}.`;
  // The index can arrive some hours after the stocks.
  return index.date < day ? `${line} The ${shortDate(day)} close is not in yet.` : line;
}

function heldLine(held: Held[]): string {
  const ways = held.map((position) => position.result ?? 0).map(direction);
  const up = ways.filter((way) => way === "gain").length;
  const down = ways.filter((way) => way === "loss").length;
  return `${up} up, ${down} down since they were bought, before fees.`;
}

/** All held positions may have the same limit; say the number only if they do. */
function limitLine(held: Held[]): string {
  const limits = new Set(held.map((position) => position.max_days));
  return limits.size === 1
    ? `Each is sold after ${[...limits][0]} trading days at the latest.`
    : "Each is sold after a fixed number of trading days at the latest.";
}

function FinishedList({ finished }: { finished: Finished[] }) {
  if (finished.length === 0) {
    return <p className="end">No trade has finished in the last two weeks.</p>;
  }
  return (
    <section className="end" aria-labelledby="finished">
      <h2 id="finished">Finished in the last two weeks</h2>
      <p className="lead">Results after fees.</p>
      <ul>
        {finished.map((trade) => (
          <li key={`${trade.ticker}-${trade.strategy}-${trade.ended}`}>
            <Link to={stockLink(trade)}>{trade.ticker}</Link>
            <span>
              {trade.not_bought ? `Not bought: ${trade.not_bought}` : trade.rule},{" "}
              {shortDate(trade.ended)}
            </span>
            {trade.result !== null && (
              <strong className={direction(trade.result)}>{percent(trade.result)}</strong>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function TodayPage() {
  const page = useData<TodayFile>("today.json");
  if (page.day === null) {
    return (
      <p className="message">No digest yet. The first one is sent after the next evening run.</p>
    );
  }
  return <TodayView page={page} now={new Date()} />;
}

export function TodayView({ page, now }: { page: Today; now: Date }) {
  const { day, signals, to_sell, held, finished, prices_until } = page;
  const all = [...to_sell, ...held];
  return (
    <>
      <header className="day">
        <h1>{longDate(day)}</h1>
        <p>
          {signals.length === 0 ? "No new signals" : count(signals.length, "new signal")}, {to_sell.length || "nothing"} to sell,{" "}
          <a href="#held">{count(all.length, "position")} held</a>.
        </p>
        <p className="index">{indexLine(page)}</p>
        {page.late && (
          <p className="warning">
            This digest went out late: the open it says to buy at had already passed.
          </p>
        )}
        {prices_until !== null && prices_until > day && (
          <p className="warning">
            Prices for {shortDate(prices_until)} are in, but its digest is not. Held positions
            already use the newer prices.
          </p>
        )}
      </header>
      <div className="columns">
        <section aria-labelledby="new">
          <h2 id="new">New signals</h2>
          {signals.length === 0 ? (
            <p className="lead">No rule fired on this day.</p>
          ) : (
            <p className="lead">
              {buyingAt(page.next_open, now)} Dots are its past trades on that stock, after fees:
              losses left of zero, wins right.
            </p>
          )}
          {signals.map((signal) => (
            <NewSignal key={`${signal.ticker}-${signal.strategy}`} signal={signal} />
          ))}
        </section>
        <section className="held" id="held" aria-labelledby="held-title">
          <h2 id="held-title">{all.length === 0 ? "Nothing held" : `${all.length} held`}</h2>
          {all.length > 0 && (
            <>
              <p className="lead">
                {heldLine(all)} {limitLine(all)} Choose one to see its record.
              </p>
              <Board toSell={to_sell} held={held} />
            </>
          )}
          <FinishedList finished={finished} />
        </section>
      </div>
    </>
  );
}
