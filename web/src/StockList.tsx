import { useState } from "react";
import { Choice } from "./Choice";
import { direction, percent, rupiah } from "./format";
import { href, Link, stockLink } from "./router";
import type { StockEntry } from "./types";

const STATES = { new: "New signal", sell: "To be sold", held: "Held" };
const AT_FIRST = 60;

const GROUPS = [
  { id: "live", name: "Live now", fits: (stock: StockEntry) => stock.live !== null },
  { id: "sending", name: "May send signals", fits: (stock: StockEntry) => stock.rules > 0 },
  { id: "all", name: "All stocks", fits: () => true },
];

/** Every stock, one line each. Always by ticker: a ranking would read as advice. */
export function StockList({ stocks, show }: { stocks: StockEntry[]; show: string | null }) {
  const [everything, setEverything] = useState(false);
  const live = stocks.some((stock) => stock.live !== null);
  // Before the first signal the live group would be an empty page.
  const wanted = show ?? (live ? "live" : "all");
  const group = GROUPS.find((one) => one.id === wanted) ?? GROUPS[2]!;
  const fitting = stocks.filter(group.fits);
  const shown = everything ? fitting : fitting.slice(0, AT_FIRST);
  return (
    <>
      <header className="day">
        <h1>Stocks</h1>
      </header>
      <Choice
        label="Which stocks"
        options={GROUPS.map((one) => ({
          name: `${one.name} (${stocks.filter(one.fits).length})`,
          to: href("/stock", { show: one.id }),
          current: one === group,
        }))}
      />
      <ul className="stock-list">
        {shown.map((stock) => (
          <li key={stock.ticker}>
            <Link to={stockLink(stock)}>
              <strong>{stock.ticker}</strong>
              <span className="name">{stock.name}</span>
              <span className="state">
                {stock.live ? STATES[stock.live] : stock.delisted ? "Delisted" : ""}
              </span>
              <span className="close">{stock.close === null ? "No prices" : rupiah(stock.close)}</span>
              <span className={`change ${stock.change === null ? "" : direction(stock.change)}`}>
                {stock.change === null ? "" : percent(stock.change)}
              </span>
            </Link>
          </li>
        ))}
      </ul>
      {fitting.length === 0 && <p>No stock is in this group now.</p>}
      {shown.length < fitting.length && (
        <button type="button" className="more" onClick={() => setEverything(true)}>
          Show all {fitting.length}
        </button>
      )}
    </>
  );
}
