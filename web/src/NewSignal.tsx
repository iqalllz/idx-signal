import { direction, percent, rupiah } from "./format";
import { PriceChart } from "./PriceChart";
import { Record } from "./Record";
import { Link, stockLink } from "./router";
import type { Signal } from "./types";

/** One new signal: what, why it fired, and how the rule did here before. */
export function NewSignal({ signal }: { signal: Signal }) {
  const { ticker, name, rule, why, last_close, move, thin } = signal;
  return (
    <article className="signal">
      <div className="top">
        <h3>
          <Link className="ticker" to={stockLink(signal)}>
            {ticker}
          </Link>
        </h3>
        {last_close !== null && (
          <span className="price">
            {rupiah(last_close)}{" "}
            {move !== null && <span className={direction(move)}>{percent(move)}</span>}
          </span>
        )}
      </div>
      <div className="company">
        <span>{name}</span>
        {thin && <span>Thinly traded</span>}
      </div>
      <PriceChart signal={signal} />
      <p>
        <strong>{rule}.</strong> {why}
      </p>
      <Record record={signal.record} quoted={signal.quoted} />
    </article>
  );
}
