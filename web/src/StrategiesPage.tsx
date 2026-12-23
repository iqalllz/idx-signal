import { useData } from "./data";
import { count, fullDate, percent, share } from "./format";
import { shade } from "./layout";
import type { Strategies, Strategy } from "./types";
import { useWidth } from "./useWidth";

// An average over a whole year moves less than one trade does.
const YEAR_STEPS: [number, number] = [0.01, 0.03];

const VERDICTS = {
  above: "More than luck gives",
  inside: "No more than luck gives",
  below: "Fewer than luck gives",
  unknown: "Not compared with luck",
  none: "No stock passed",
};

/** How many stocks passed (dot), against what random dates gave (band). */
function LuckBand({ rule, most }: { rule: Strategy; most: number }) {
  const [ref, width] = useWidth<HTMLDivElement>(300);
  const { luck, passed } = rule;
  const x = (stocks: number) => 7 + (stocks / most) * (width - 14);
  // Keep a number inside the drawing when its mark is near an edge.
  const anchor = (at: number) => (at < 40 ? "start" : at > width - 40 ? "end" : "middle");
  const place = (at: number) => (at < 40 ? 0 : at > width - 40 ? width : at);
  const middle = luck ? (x(luck.low) + x(luck.high)) / 2 : 0;
  return (
    <div ref={ref}>
      <svg
        height={58}
        viewBox={`0 0 ${width} 58`}
        role="img"
        aria-label={`${count(passed, "stock")} passed${luck ? `; by luck ${luck.low} to ${luck.high}` : ""}`}
      >
        <line className="rule" x1={0} x2={width} y1={29} y2={29} />
        {luck && (
          <>
            <rect
              className="luck"
              x={x(luck.low) - 3}
              y={21}
              width={x(luck.high) - x(luck.low) + 6}
              height={16}
              rx={3}
            />
            <text x={place(middle)} y={54} textAnchor={anchor(middle)}>
              by luck {luck.low === luck.high ? luck.low : `${luck.low} to ${luck.high}`}
            </text>
          </>
        )}
        <circle className="signal-day" cx={x(passed)} cy={29} r={6} />
        <text className="strong" x={place(x(passed))} y={14} textAnchor={anchor(x(passed))}>
          {passed} passed
        </text>
      </svg>
    </div>
  );
}

function sendsLine(rule: Strategy, needed: number): string {
  if (rule.gate?.on_trial) return "Under test: sends no signals yet.";
  if (rule.sends > 0) return `Sends signals for ${count(rule.sends, "stock")}.`;
  if (rule.enough_trades === 0) {
    return `Sends no signals: no stock reached ${needed} trades.`;
  }
  if (rule.passed === 0) {
    return `Sends no signals: no stock had both ${needed} trades and an average above zero.`;
  }
  if (!rule.makes_money) return "Sends no signals: it loses money over all stocks together.";
  return "Sends no signals.";
}

function RuleRow({ rule, page, most }: { rule: Strategy; page: Strategies; most: number }) {
  const { name, what, gate, trades, win_rate, typical, average, years } = rule;
  return (
    <article className="rule-row">
      <div>
        <h2>{name}</h2>
        <p>{what}</p>
        <p>
          <strong>{sendsLine(rule, page.min_trades)}</strong>
        </p>
        {gate && (
          <p className="note">
            Test of the whole rule: {gate.passed ? "passed" : `failed, ${gate.reason}`}.
          </p>
        )}
      </div>
      <div>
        <h3>{VERDICTS[rule.verdict]}</h3>
        <LuckBand rule={rule} most={most} />
      </div>
      <div>
        <h3>Average trade per year</h3>
        <ul className="year-tiles">
          {years.map(({ year, average: result, trades: made }) => (
            <li key={year} className={`tile ${shade(result, YEAR_STEPS)}`} title={count(made, "trade")}>
              {year}
              <span>{percent(result)}</span>
            </li>
          ))}
        </ul>
        {trades > 0 && win_rate !== null && typical !== null && average !== null && (
          <p className="note">
            {trades.toLocaleString("en-US")} trades, {share(win_rate)} won. Typical{" "}
            {percent(typical)}, average {percent(average)}.
          </p>
        )}
      </div>
    </article>
  );
}

/** Did stocks with a good record do better the year after? */
function Carried({ page }: { page: Strategies }) {
  const years = [...new Set(page.rules.flatMap((rule) => rule.carried.map((one) => one.year)))].sort();
  return (
    <section className="wide" aria-labelledby="carried">
      <h2 id="carried">Does a good record carry over?</h2>
      <p className="lead">
        Signals go to stocks where the rule did well before. To test that idea, each year's stocks
        are split by their record up to 1 January. Each cell shows the average trade that year: good
        record first, then the rest.
      </p>
      {years.length === 0 ? (
        <p>There are too few trades to tell.</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Rule</th>
                {years.map((year) => (
                  <th key={year} scope="col">
                    {year}
                  </th>
                ))}
                <th scope="col">Good did better</th>
              </tr>
            </thead>
            <tbody>
              {page.rules.map(({ strategy, name, carried }) => {
                const better = carried.filter(({ good, poor }) => good > poor).length;
                return (
                  <tr key={strategy}>
                    <th scope="row">{name}</th>
                    {years.map((year) => {
                      const one = carried.find((entry) => entry.year === year);
                      return (
                        <td key={year}>
                          {one ? (
                            <>
                              <strong>{percent(one.good)}</strong>
                              <small>{percent(one.poor)}</small>
                            </>
                          ) : (
                            <small>too few</small>
                          )}
                        </td>
                      );
                    })}
                    <td>
                      {carried.length === 0
                        ? "Cannot tell"
                        : `${better} of ${count(carried.length, "year")}`}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="note">
        A record needs {page.min_record} trades or more, and a year counts when both groups made at
        least {page.min_group}. A few years cannot settle it.
      </p>
    </section>
  );
}

function Settings({ rules }: { rules: Strategy[] }) {
  return (
    <details>
      <summary>Settings chosen each year</summary>
      <p className="lead">
        Each year's settings were tuned only on the years before it. "Live" is what the daily
        signals use now, except for rules under test, which send none.
      </p>
      {rules.map(({ strategy, name, settings, combinations }) => (
        <div key={strategy} className="settings">
          <h3>{name}</h3>
          <p>{settings.map(({ year, key }) => `${year === "live" ? "Live" : year}: ${key}`).join("; ")}</p>
          <p className="note">
            Called {strategy} in the code.
            {combinations !== null && ` The best of ${combinations} combinations.`}
          </p>
        </div>
      ))}
    </details>
  );
}

export function StrategiesView({ page }: { page: Strategies }) {
  const { rules, coverage, repeats, min_trades } = page;
  if (rules.length === 0) return <p className="message">There are no backtest results yet.</p>;
  // One scale for all rules, so that the bands can be compared.
  const most = Math.max(...rules.map((rule) => Math.max(rule.passed, rule.luck?.high ?? 0)), 1);
  const beat = rules.filter((rule) => rule.verdict === "above").length;
  return (
    <>
      <header className="day">
        <h1>Do the rules beat luck?</h1>
        <p>
          {beat === 0 ? "None" : beat} of the {rules.length} rules found more good stocks than luck
          would.
        </p>
        <p className="lead">
          A stock passes a rule with at least {min_trades} past trades that made money on average,
          after fees. Some pass by luck, so the same trades were also placed on random dates
          {repeats !== null && `, ${repeats} times`}. The band shows how many stocks passed that way.
        </p>
        {!page.consistent && (
          <p className="warning">
            The backtest is being updated, so numbers may not match until it has finished.
          </p>
        )}
      </header>
      {rules.map((rule) => (
        <RuleRow key={rule.strategy} rule={rule} page={page} most={most} />
      ))}
      <Carried page={page} />
      <Settings rules={rules} />
      {coverage && (
        <p className="end lead">
          The backtest covers {coverage.stocks} stocks up to {fullDate(coverage.until)}, of which{" "}
          {coverage.delisted} delisted. Another {coverage.without_prices} delisted stocks have no
          prices and are missing, which can make results look better than they were, most of all for
          rules that buy after a fall. The past board of {coverage.board_unknown} stocks is unknown.
        </p>
      )}
    </>
  );
}

export function StrategiesPage() {
  return <StrategiesView page={useData<Strategies>("strategies.json")} />;
}
