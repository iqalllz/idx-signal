// The other pages are still the Streamlit app. Its address comes from the build
// setting VITE_DASHBOARD_URL; without it, links go to a Streamlit on this computer.
const HOME: string = import.meta.env.VITE_DASHBOARD_URL ?? "http://localhost:8501";

export function pageLink(page: string): string {
  return `${HOME.replace(/\/$/, "")}/${page}`;
}

export function stockLink(position: { ticker: string; strategy: string }): string {
  const { ticker, strategy } = position;
  return `${pageLink("stock")}?${new URLSearchParams({ ticker, strategy })}`;
}
