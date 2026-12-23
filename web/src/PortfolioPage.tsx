import { BalanceChart } from "./BalanceChart";
import { Choice } from "./Choice";
import { useData } from "./data";
import { direction, fullDate, millions, monthYear, percent, share } from "./format";
import { href, Link, useRouter } from "./router";
import type { Balances, Outcome, Period, Portfolio, PortfolioFile } from "./types";

const inMillions = (money: number) => money / 1e6;
const amountName = (money: number) => `Rp${inMillions(money)}m`;

/** "since Sep 2025", or "since 2023" for a period that starts with the year. */
function since(period: Period): string {
  const start = period.start;
  return `since ${start.endsWith("-01-01") ? start.slice(0, 4) : monthYear(start)}`;
}

function Answer({ question, answer, detail }: { question: string; answer: string; detail?: string }) {
  return (
    <div>
      <dt>{question}</dt>
      <dd>
        <strong>{answer}</strong>
        {detail && <span>{detail}</span>}
      </dd>
    </div>
  );
}

function Answers({ result }: { result: Outcome }) {
  const { became, money, ihsg, verdict, beaten, runs } = result;
  const yes = (truth: boolean) => (truth ? "Yes" : "No");
  const chance =
    verdict === "too little history"
      ? {
          answer: "Too little history",
          detail: "Fewer than half of the stocks it bought had 5 earlier trades.",
        }
      : {
          answer: yes(verdict === "helps"),
          detail: `Better than ${beaten?.toLocaleString("en-US")} of ${runs.toLocaleString("en-US")} runs that chose by chance. Yes needs more than ${Math.round(0.99 * runs).toLocaleString("en-US")}.`,
        };
  return (
    <dl className="answers">
      <Answer
        question="Did it make money?"
        answer={yes(became > money)}
        detail={`Its worst fall on the way was ${percent(-Math.abs(result.worst_fall))}.`}
      />
      <Answer
        question="Did it do better than IHSG?"
        answer={ihsg === null ? "Not known" : yes(became > ihsg)}
        detail={
          ihsg === null
            ? undefined
            : `The same money in IHSG became ${millions(ihsg)} (${percent(ihsg / money - 1)}).`
        }
      />
      <Answer question="Did choosing by record help?" {...chance} />
    </dl>
  );
}

type Shown = { portfolio: Portfolio; period: Period; result: Outcome };

/** What the address asks for; anything unknown falls back to the main setting. */
export function choose(file: PortfolioFile, query: URLSearchParams): Shown | null {
  const portfolio =
    file.portfolios.find((one) => one.id === query.get("portfolio")) ?? file.portfolios[0];
  if (!portfolio || !("main_money" in file)) return null;
  const period =
    portfolio.periods.find((one) => one.id === query.get("period")) ??
    portfolio.periods.find((one) => one.id === "since_digest") ??
    portfolio.periods[0]!;
  const result =
    period.amounts.find((one) => String(inMillions(one.money)) === query.get("money")) ??
    period.amounts.find((one) => one.money === file.main_money) ??
    period.amounts[0]!;
  return { portfolio, period, result };
}

function AllPortfolios({ file, shown }: { file: PortfolioFile; shown: Shown }) {
  const { period, result } = shown;
  const rows = file.portfolios.flatMap((portfolio) => {
    const same = portfolio.periods
      .find((one) => one.id === period.id)
      ?.amounts.find((one) => one.money === result.money);
    return same ? [{ portfolio, same }] : [];
  });
  return (
    <section className="wide" aria-labelledby="all">
      <h2 id="all">
        What {amountName(result.money)} became {since(period)}
      </h2>
      <table>
        <thead>
          <tr>
            <th scope="col">Follow</th>
            <th scope="col">Best record first</th>
            <th scope="col">By chance</th>
            <th scope="col">Worst fall</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ portfolio, same }) => (
            <tr key={portfolio.id} className={portfolio.id === shown.portfolio.id ? "current" : ""}>
              <th scope="row">
                <Link to={address(shown, { portfolio: portfolio.id })}>{portfolio.name}</Link>
              </th>
              <td>
                {millions(same.became)}
                <small className={direction(same.became / same.money - 1)}>
                  {percent(same.became / same.money - 1)}
                </small>
              </td>
              <td>{millions(same.random)}</td>
              <td>{percent(-Math.abs(same.worst_fall))}</td>
            </tr>
          ))}
          {result.ihsg !== null && (
            <tr>
              <th scope="row">IHSG</th>
              <td>
                {millions(result.ihsg)}
                <small className={direction(result.ihsg / result.money - 1)}>
                  {percent(result.ihsg / result.money - 1)}
                </small>
              </td>
              <td />
              <td>
                {result.ihsg_worst_fall !== null && percent(-Math.abs(result.ihsg_worst_fall))}
              </td>
            </tr>
          )}
        </tbody>
      </table>
      <p className="note">By chance is the middle one of the runs that chose at random.</p>
    </section>
  );
}

function OtherLimits({ shown, start }: { shown: Shown; start: number }) {
  const { limits } = shown.period;
  const perDay = [...new Set(limits.map((one) => one.per_day))];
  const stocks = [...new Set(limits.map((one) => one.stocks))];
  return (
    <details>
      <summary>Other limits</summary>
      <p className="lead">
        {shown.portfolio.name}, {since(shown.period)}, starting with {amountName(start)}. The marked limits were
        fixed before the first run. If the others are far apart, luck decides a lot.
      </p>
      <table>
        <thead>
          <tr>
            <th scope="col">At most</th>
            {perDay.map((n) => (
              <th key={n} scope="col">
                {n} a day
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {stocks.map((n) => (
            <tr key={n}>
              <th scope="row">{n} stocks</th>
              {perDay.map((day) => {
                const one = limits.find((limit) => limit.stocks === n && limit.per_day === day);
                return (
                  <td key={day} className={one?.main ? "marked" : ""}>
                    {one ? millions(one.became) : ""}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

const LEFT_OUT = [
  "The rules were chosen knowing 2023 to 2026, most of all the ones under test.",
  "Settings are renewed once a year here, but every month in the digest.",
  "A signal that could not be bought at the open is missing. In real life you might have picked it and missed another one.",
  "Stocks under special monitoring are left out of the digest but included here, because their past board is unknown.",
  "A stock that stopped trading keeps its last price here. In real life it may be worth nothing.",
  "Stock results include dividends and IHSG does not, which favours the stocks a little.",
  "Some delisted stocks have no prices, which flatters rules that buy after a fall.",
];

function address(shown: Shown, change: { portfolio?: string; period?: string; money?: number }) {
  return href("/portfolio", {
    portfolio: change.portfolio ?? shown.portfolio.id,
    period: change.period ?? shown.period.id,
    money: String(inMillions(change.money ?? shown.result.money)),
  });
}

export function PortfolioView({ file, shown, lines }: { file: PortfolioFile; shown: Shown; lines: Balances }) {
  const { portfolio, period, result } = shown;
  if (!("max_stocks" in file)) return null;
  return (
    <>
      <header className="day">
        <h1>
          {amountName(result.money)} became {millions(result.became)}
        </h1>
        <p>
          A simulation: if you had followed{" "}
          {portfolio.id === "digest" ? "the digest" : `the rule "${portfolio.name}"`} {since(period)},
          with at most {file.max_stocks} stocks and {file.max_per_day} new buys a day, after fees.
        </p>
        <p className="lead">
          {portfolio.what} With more signals than places, the stock with the best record until then
          goes first.
        </p>
        {portfolio.on_trial && (
          <p className="warning">
            This rule was chosen after seeing these years, so it looks better than it is. The silent
            trial on the Live page is the fair test.
          </p>
        )}
      </header>
      <div className="choices">
        <Choice
          label="Follow"
          options={file.portfolios.map((one) => ({
            name: one.name,
            to: address(shown, { portfolio: one.id }),
            current: one.id === portfolio.id,
          }))}
        />
        <Choice
          label="Starting money"
          options={period.amounts.map(({ money }) => ({
            name: amountName(money),
            to: address(shown, { money }),
            current: money === result.money,
          }))}
        />
        {portfolio.periods.length > 1 && (
          <Choice
            label="Period"
            options={portfolio.periods.map((one) => ({
              name: since(one).replace("since", "Since"),
              to: address(shown, { period: one.id }),
              current: one.id === period.id,
            }))}
          />
        )}
      </div>
      <BalanceChart lines={lines} start={inMillions(result.money)} />
      <Answers result={result} />
      <p className="lead">
        It bought {result.bought.toLocaleString("en-US")} times
        {result.win_rate !== null && `, and ${share(result.win_rate)} of the finished trades won`}.
        It had to skip {share(result.skipped)} of the signals. Simulated from{" "}
        {fullDate(period.start)} to {fullDate(period.end)}.
      </p>
      <AllPortfolios file={file} shown={shown} />
      <OtherLimits shown={shown} start={file.main_money} />
      <details>
        <summary>What this leaves out</summary>
        <ul className="plain">
          {LEFT_OUT.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </details>
    </>
  );
}

function WithLines({ file, shown }: { file: PortfolioFile; shown: Shown }) {
  const { portfolio, period, result } = shown;
  const name = `${portfolio.id}-${period.id}-${inMillions(result.money)}`;
  return <PortfolioView file={file} shown={shown} lines={useData(`balance/${name}.json`)} />;
}

export function PortfolioPage() {
  const file = useData<PortfolioFile>("portfolio.json");
  const shown = choose(file, useRouter().address.query);
  if (!shown) {
    return (
      <p className="message">The simulation has not run for the newest backtest yet.</p>
    );
  }
  return <WithLines file={file} shown={shown} />;
}
