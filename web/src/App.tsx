import { Component, type ReactNode, Suspense, useEffect, useRef } from "react";
import { LivePage } from "./LivePage";
import { PortfolioPage } from "./PortfolioPage";
import { type Address, Link, RouterProvider, useRouter } from "./router";
import { SearchBox } from "./SearchBox";
import { StockPage } from "./StockPage";
import { StrategiesPage } from "./StrategiesPage";
import { TodayPage } from "./TodayPage";

const PAGES = [
  { path: "/", name: "Today", show: TodayPage },
  { path: "/stock", name: "Stocks", show: StockPage },
  { path: "/strategies", name: "Strategies", show: StrategiesPage },
  { path: "/portfolio", name: "Portfolio", show: PortfolioPage },
  { path: "/live", name: "Live", show: LivePage },
];

/** Catches a data file that did not load. Only a class can do this in React. */
class Failure extends Component<{ address: Address; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidUpdate(before: { address: Address }) {
    // Another choice may have its file, so try again.
    if (this.state.failed && before.address !== this.props.address) {
      this.setState({ failed: false });
    }
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <p className="message">The data did not load. Check your connection, then reload the page.</p>
    );
  }
}

function Site() {
  const { address, waiting } = useRouter();
  // The Streamlit app also has /today, and digests may link to it.
  const path = address.path === "/today" ? "/" : address.path;
  const page = PAGES.find((one) => one.path === path);
  const ticker = path === "/stock" ? address.query.get("ticker")?.toUpperCase() : undefined;
  const place = `${path} ${ticker ?? ""}`;
  const main = useRef<HTMLElement>(null);
  const shown = useRef(place);

  useEffect(() => {
    document.title = `${ticker ?? page?.name ?? "Not found"}, idx-signal`;
    if (shown.current === place) return;
    // Another page: start at its top, or where it was left when going back. A screen
    // reader starts there too.
    shown.current = place;
    window.scrollTo(0, address.top);
    main.current?.focus({ preventScroll: true });
  }, [place, ticker, page, address]);

  return (
    <>
      <header className="bar">
        <nav className="pages" aria-label="Pages">
          {PAGES.map(({ path: to, name }) => (
            <Link key={to} to={to} current={to === path}>
              {name}
            </Link>
          ))}
        </nav>
        <SearchBox />
      </header>
      <main className="page" ref={main} tabIndex={-1} aria-busy={waiting}>
        <Suspense fallback={<p className="message">Loading.</p>}>
          {/* The key gives every page and stock a fresh start. */}
          <Failure key={place} address={address}>
            {page ? <page.show /> : <p className="message">There is no page at this address.</p>}
          </Failure>
        </Suspense>
        <footer>Strategy output based on past data. Not investment advice.</footer>
      </main>
    </>
  );
}

export function App() {
  return (
    <RouterProvider>
      <Site />
    </RouterProvider>
  );
}
