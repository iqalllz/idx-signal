import { Choice } from "./Choice";
import { useData } from "./data";
import { direction, fullDate, percent, rupiah, share } from "./format";
import { DotStrip, recordWords } from "./Record";
import { href, useRouter } from "./router";
import { SignalPanel, signalLine } from "./SignalPanel";
import { StockChart } from "./StockChart";
import { StockList } from "./StockList";
import type { Stock, StockEntry, StockRule } from "./types";

/** "/stock" is the list of all stocks, "/stock?ticker=BBCA" is one of them. */
export function StockPage() {
  const { address } = useRouter();
  const stocks = useData<StockEntry[]>("stocks.json");
  // Upper-case and trimmed, so "bbca " from a hand-typed address works too.
  const ticker = address.query.get("ticker")?.trim().toUpperCase();
  if (!ticker) return <StockList stocks={stocks} show={address.query.get("show")} />;
  if (!stocks.some((stock) => stock.ticker === ticker)) {
    return (
      <p className="message">
        {ticker} is not a listed stock. Search for a ticker or a company name above.
      </p>
    );
  }
  return <OneStock ticker={ticker} wanted={address.query.get("strategy")} />;
}

function OneStock({ ticker, wanted }: { ticker: string; wanted: string | null }) {
  const stock = useData<Stock>(`stock/${encodeURIComponent(ticker)}.json`);
  return <StockView stock={stock} wanted={wanted} />;
}

function Warnings({ stock }: { stock: Stock }) {
  return (
    <>
      {stock.special && (
        <p className="warning">On the special monitoring board, so it never sends signals.</p>
      )}
      {stock.delisted && <p className="warning">Delisted: no longer traded on the exchange.</p>}
      {stock.board_unknown && (
        <p className="note">
          It is on a special board now and may have traded under other rules before, so its past
          trades say less.
        </p>
      )}
    </>
  );
}

/** Every past trade of the rule on this stock, and the plain yes/no checks. */
function PastRecord({ rule }: { rule: StockRule }) {
  const { record, checks, numbers, status, sends } = rule;
  return (
    <section aria-labelledby="record">
      <h2 id="record">Has this worked before?</h2>
      <p className="lead">
        Every past trade of this rule on this stock, after fees, in years the rule was not tuned
        on.
      </p>
      {record.returns.length === 0 ? (
        <p>This rule made no trades on this stock in the test years.</p>
      ) : (
        <>
          <DotStrip returns={record.returns} />
          <p>{recordWords(record)}</p>
        </>
      )}
      {status && <p className={sends ? "verdict sends" : "verdict"}>{status}</p>}
      {checks.length > 0 && (
        <ul className="checks">
          {checks.map((check) => (
            <li key={check.words}>
              <strong className={check.passed ? "yes" : "no"}>{check.passed ? "Yes" : "No"}</strong>
              <span>
                {check.words}
                {!check.decides && <em> (good to know, does not decide)</em>}
              </span>
            </li>
          ))}
        </ul>
      )}
      {numbers && record.returns.length > 0 && (
        <p className="note">
          {numbers.worst_fall !== null &&
            `Largest fall from a peak ${percent(-Math.abs(numbers.worst_fall))}. `}
          {numbers.days_in_market !== null &&
            `Held the stock ${Math.round(numbers.days_in_market)}% of the time. `}
          {numbers.ihsg !== null && `IHSG over the same period ${percent(numbers.ihsg)}.`}
        </p>
      )}
    </section>
  );
}

function LiveHistory({ rule }: { rule: StockRule }) {
  if (rule.signals.length < 2) return null; // one signal is already shown in full
  return (
    <section aria-labelledby="signals">
      <h2 id="signals">All live signals</h2>
      <ul className="rows">
        {rule.signals.map((signal) => (
          <li key={signal.fired}>
            <span>{fullDate(signal.fired)}</span>
            <span>{signalLine(signal)}</span>
            {signal.result !== null && (
              <strong className={direction(signal.result)}>{percent(signal.result)}</strong>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function StockView({ stock, wanted }: { stock: Stock; wanted: string | null }) {
  const { ticker, name, board, change, days, rules } = stock;
  const last = days.at(-1);
  const rule =
    rules.find((one) => one.strategy === wanted) ??
    rules.find((one) => one.strategy === stock.first_rule);
  return (
    <>
      <header className="day stock">
        <div className="top">
          <h1 className="ticker">{ticker}</h1>
          {last && (
            <span className="price">
              {rupiah(last[4])}{" "}
              {change !== null && <span className={direction(change)}>{percent(change)}</span>}
            </span>
          )}
        </div>
        <div className="company">
          <span>
            {name}
            {board && `, ${board} board`}
          </span>
          {last && <span>{fullDate(last[0])}</span>}
        </div>
        <Warnings stock={stock} />
      </header>
      {rules.length > 1 && (
        <Choice
          label="Rule"
          options={rules.map((one) => ({
            name: one.name,
            to: href("/stock", { ticker, strategy: one.strategy }),
            current: one === rule,
          }))}
        />
      )}
      {rule && <p className="lead">{rule.what}</p>}
      <div className="columns chart-first">
        <div>
          {days.length === 0 ? (
            <p>There are no prices for this stock.</p>
          ) : (
            <StockChart days={days} rule={rule} />
          )}
          {rule?.signals[0] && <SignalPanel signal={rule.signals[0]} close={last?.[4]} />}
        </div>
        <div className="side">
          {rule ? (
            <>
              <PastRecord rule={rule} />
              <LiveHistory rule={rule} />
            </>
          ) : (
            <p>No rule has been tested on this stock.</p>
          )}
          {rules.length > 1 && <Rules stock={stock} />}
        </div>
      </div>
    </>
  );
}

/** All rules on this stock in one table: which one to look at next. */
function Rules({ stock }: { stock: Stock }) {
  return (
    <section aria-labelledby="rules">
      <h2 id="rules">Every rule on {stock.ticker}</h2>
      <table>
        <thead>
          <tr>
            <th scope="col">Rule</th>
            <th scope="col">Trades</th>
            <th scope="col">Won</th>
            <th scope="col">Average</th>
          </tr>
        </thead>
        <tbody>
          {stock.rules.map(({ strategy, name, record, sends }) => (
            <tr key={strategy}>
              <th scope="row">
                {name}
                {sends && <small>May send signals</small>}
              </th>
              <td>{record.returns.length}</td>
              <td>{record.won === undefined ? "" : share(record.won / record.returns.length)}</td>
              <td className={record.average === undefined ? "" : direction(record.average)}>
                {record.average === undefined ? "" : percent(record.average)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
