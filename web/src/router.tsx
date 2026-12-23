// Pages without reloading: the address decides what is shown, links only change it.
// The addresses are the ones the Streamlit app has, so links in old digests still fit.
import {
  createContext,
  type MouseEvent,
  type ReactNode,
  useContext,
  useEffect,
  useState,
  useTransition,
} from "react";

/** `top`: how far down the page was when it was left, for the back button. */
export type Address = { path: string; query: URLSearchParams; top: number };

function current(top = 0): Address {
  // "/stock/" and "/stock" are the same page.
  const path = window.location.pathname.replace(/(.)\/$/, "$1");
  return { path, query: new URLSearchParams(window.location.search), top };
}

type Router = { address: Address; waiting: boolean; go: (href: string) => void };

const RouterContext = createContext<Router>({
  address: { path: "/", query: new URLSearchParams(), top: 0 },
  waiting: false,
  go: () => {},
});

export const useRouter = () => useContext(RouterContext);

export function RouterProvider({ children }: { children: ReactNode }) {
  const [address, setAddress] = useState(() => current());
  // A transition keeps the old page on screen until the new one has its data.
  const [waiting, startTransition] = useTransition();

  useEffect(() => {
    const back = (event: PopStateEvent) =>
      startTransition(() => setAddress(current(event.state?.top)));
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, []);

  const go = (href: string) => {
    const from = window.location.pathname + window.location.search;
    if (href !== from) {
      window.history.replaceState({ top: window.scrollY }, "");
      window.history.pushState(null, "", href);
    }
    startTransition(() => setAddress(current()));
  };
  return <RouterContext value={{ address, waiting, go }}>{children}</RouterContext>;
}

type LinkProps = {
  to: string;
  className?: string;
  current?: boolean;
  children: ReactNode;
  onGo?: () => void;
};

/** A normal link (it can be copied, or opened in a new tab) that does not reload. */
export function Link({ to, className, current: isCurrent, children, onGo }: LinkProps) {
  const { go } = useRouter();
  const click = (event: MouseEvent) => {
    // Leave "open in a new tab" and the like to the browser.
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    event.preventDefault();
    onGo?.();
    go(to);
  };
  return (
    <a href={to} className={className} onClick={click} aria-current={isCurrent ? "page" : undefined}>
      {children}
    </a>
  );
}

/** An address with its choices, leaving out the empty ones. */
export function href(path: string, choices: Record<string, string | undefined>): string {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(choices)) if (value) query.set(name, value);
  const text = query.toString();
  return text ? `${path}?${text}` : path;
}

export function stockLink(position: { ticker: string; strategy?: string }): string {
  return href("/stock", { ticker: position.ticker, strategy: position.strategy });
}
