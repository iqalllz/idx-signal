import { useData } from "./data";
import { count, direction, fullDate, outcome, percent, share, shortDate } from "./format";
import { DotStrip } from "./Record";
import { Link, stockLink } from "./router";
import type { Live, TrialRule } from "./types";

const CLOSED_SHOWN = 20;

/** One block per trade that is needed before a rule can be judged. */
function Progress({ done, needed }: { done: number; needed: number }) {
  return (
    <div className="day-blocks" role="img" aria-label={`${done} of ${needed}`}>
      {Array.from({ length: needed }, (_, n) => (
        <span key={n} className={n < done ? "over" : ""} />
      ))}
    </div>
  );
}

function dueLine({ waiting, days }: Live["due"]): string {
  if (waiting > 0) {
    return `${count(waiting, "held position is", "held positions are")} waiting to be sold.`;
  }
  if (days === null) return "";
  return `The first held position is sold within ${count(days, "trading day")} at the latest.`;
}

const FATES = [
  { key: "waiting", name: "Waiting to be bought" },
  { key: "not_filled", name: "Could not be bought" },
  { key: "held", name: "Held" },
  { key: "closed", name: "Sold" },
] as const;

/** Every signal that was sent, in one bar: what became of it. */
function Fates({ counts }: { counts: Live["counts"] }) {
  return (
    <section aria-labelledby="fates">
      <h2 id="fates">What became of {count(counts.sent, "signal")}</h2>
      <div className="fates" aria-hidden="true">
        {FATES.filter(({ key }) => counts[key] > 0).map(({ key }) => (
          <span key={key} className={key} style={{ flexGrow: counts[key] }} />
        ))}
      </div>
      <ul className="legend">
        {FATES.map(({ key, name }) => (
          <li key={key} className={key}>
            <strong>{counts[key]}</strong> {name.toLowerCase()}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Judged({ page }: { page: Live }) {
  return (
    <section aria-labelledby="judged">
      <h2 id="judged">Live against what was promised</h2>
      <p className="lead">
        Promised is what the digest quoted when it sent these same signals. All after fees.
      </p>
      {page.rules.map((rule) => (
        <article key={rule.name} className="judged">
          <h3>{rule.name}</h3>
          {!rule.enough && (
            <>
              <p>
                Too few to judge: {rule.closed} of {page.needed} trades sold.
              </p>
              <Progress done={rule.closed} needed={page.needed} />
            </>
          )}
          <DotStrip returns={rule.returns} />
          <table>
            <thead>
              <tr>
                <td />
                <th scope="col">Live</th>
                <th scope="col">Promised</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">Average trade</th>
                <td className={direction(rule.average)}>{percent(rule.average)}</td>
                <td>{rule.quoted_average === null ? "n/a" : percent(rule.quoted_average)}</td>
              </tr>
              <tr>
                <th scope="row">Won</th>
                <td>{share(rule.win_rate)}</td>
                <td>{rule.quoted_win_rate === null ? "n/a" : share(rule.quoted_win_rate)}</td>
              </tr>
            </tbody>
          </table>
        </article>
      ))}
    </section>
  );
}

function TrialRow({ rule, needed }: { rule: TrialRule; needed: number }) {
  const { name, signals, held, closed, win_rate, average, per_day, ihsg } = rule;
  return (
    <article className="judged">
      <h3>{name}</h3>
      {rule.also_sent && (
        <p className="note">
          An older rule: the digest still sends it for the stocks that qualified. Here it is followed
          on every stock.
        </p>
      )}
      <p>
        {count(signals, "signal")}, {held} held, {closed} sold.
      </p>
      {closed < needed || average === null || win_rate === null ? (
        <>
          <p>
            Too early to say: {closed} of {needed} sold.
          </p>
          <Progress done={closed} needed={needed} />
        </>
      ) : (
        <p>
          Won {share(win_rate)}. The average trade {outcome(average)}
          {per_day !== null && `, or ${percent(per_day)} when every signal day counts once`}.
          {ihsg !== null && ` IHSG over the same days: ${percent(ihsg)}.`}
        </p>
      )}
    </article>
  );
}

function Trial({ trial }: { trial: NonNullable<Live["trial"]> }) {
  const judged = trial.rules.some((rule) => rule.closed >= trial.needed);
  return (
    <section aria-labelledby="trial">
      <h2 id="trial">Rules under test, not sent</h2>
      <p className="lead">
        Followed since {fullDate(trial.since)}, to see whether they work on days nobody had seen when
        they were chosen.
      </p>
      {trial.rules.length === 0 && <p>No rule under test has given a signal yet.</p>}
      {trial.rules.map((rule) => (
        <TrialRow key={rule.name} rule={rule} needed={trial.needed} />
      ))}
      {judged && trial.sent.length > 0 && (
        <p className="note">
          The rules in the digest over the same time:{" "}
          {trial.sent
            .map((rule) => `${rule.name}, ${rule.closed} sold, average ${percent(rule.average ?? 0)}`)
            .join("; ")}
          .
        </p>
      )}
    </section>
  );
}

export function LiveView({ page }: { page: Live }) {
  const { counts, needed, held, closed, trial } = page;
  const early = counts.closed === 0;
  const up = held.filter((result) => direction(result) === "gain").length;
  return (
    <>
      <header className="day">
        <h1>{early ? "Too early to say if it works" : "Is it working live?"}</h1>
        {early ? (
          <>
            <p>
              No live trade has been sold yet. A rule is judged once {needed} of its trades are.{" "}
              {dueLine(page.due)}
            </p>
            <Progress done={0} needed={needed} />
          </>
        ) : (
          <p>
            {count(counts.closed, "live trade")} sold so far, {counts.held} still held.
          </p>
        )}
      </header>
      <div className="columns">
        <div className="stack">
          <Fates counts={counts} />
          {held.length > 0 && (
            <section aria-labelledby="held-now">
              <h2 id="held-now">
                {up} of {held.length} held are up
              </h2>
              <p className="lead">
                Before fees and not final, so not compared with the backtest. Each dot is one held
                position.
              </p>
              <DotStrip returns={held} />
              <p>
                <Link to="/">See them by days left</Link>
              </p>
            </section>
          )}
        </div>
        <div className="stack">
          {!early && <Judged page={page} />}
          {trial && <Trial trial={trial} />}
          {closed.length > 0 ? (
            <section aria-labelledby="sold">
              <h2 id="sold">Sold</h2>
              <ul className="rows">
                {closed.slice(0, CLOSED_SHOWN).map((trade) => (
                  <li key={`${trade.ticker}-${trade.strategy}-${trade.sold}`}>
                    <Link to={stockLink(trade)}>{trade.ticker}</Link>
                    <span>
                      {trade.rule}, {shortDate(trade.sold)}
                    </span>
                    <strong className={direction(trade.result)}>{percent(trade.result)}</strong>
                  </li>
                ))}
              </ul>
              {closed.length > CLOSED_SHOWN && (
                <p className="note">
                  The newest {CLOSED_SHOWN} of {closed.length}.
                </p>
              )}
            </section>
          ) : (
            <section aria-labelledby="next">
              <h2 id="next">What will be here</h2>
              <p>
                Once trades are sold, this page compares their results with the record the digest
                quoted when it sent them. That is the real test: a backtest can look good by luck.
              </p>
            </section>
          )}
        </div>
      </div>
    </>
  );
}

export function LivePage() {
  return <LiveView page={useData<Live>("live.json")} />;
}
