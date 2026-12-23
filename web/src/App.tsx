import { useEffect, useState } from "react";
import { pageLink } from "./links";
import { TodayPage } from "./TodayPage";
import type { Page } from "./types";

const OTHER_PAGES = ["Stock", "Strategies", "Portfolio", "Live"];

type State = { status: "loading" } | { status: "failed" } | { status: "ready"; page: Page };

async function loadPage(): Promise<Page> {
  // no-cache: ask the server each time whether a newer file is there.
  const response = await fetch("/today.json", { cache: "no-cache" });
  if (!response.ok) throw new Error(`today.json: ${response.status}`);
  return response.json();
}

function Content({ state }: { state: State }) {
  if (state.status === "loading") return <p className="message">Loading today's signals.</p>;
  if (state.status === "failed") {
    return (
      <p className="message">
        The data did not load. Check your connection, then reload the page.
      </p>
    );
  }
  if (state.page.day === null) {
    return (
      <p className="message">No digest yet. The first one is sent after the next evening run.</p>
    );
  }
  return <TodayPage page={state.page} now={new Date()} />;
}

export function App() {
  const [state, setState] = useState<State>({ status: "loading" });
  useEffect(() => {
    loadPage().then(
      (page) => setState({ status: "ready", page }),
      () => setState({ status: "failed" }),
    );
  }, []);
  return (
    <>
      <nav className="pages" aria-label="Pages">
        <a href="/" aria-current="page">
          Today
        </a>
        {OTHER_PAGES.map((name) => (
          <a key={name} href={pageLink(name.toLowerCase())}>
            {name}
          </a>
        ))}
      </nav>
      <main className="page">
        <Content state={state} />
        <footer>Strategy output based on past data. Not investment advice.</footer>
      </main>
    </>
  );
}
