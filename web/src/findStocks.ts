import type { StockEntry } from "./types";

/**
 * The stocks that fit what was typed, the likeliest first: the exact ticker, then
 * tickers that start with it, then names with a word that starts with it, then the rest.
 */
export function findStocks(stocks: StockEntry[], typed: string, limit = 8): StockEntry[] {
  const words = typed.trim().toLowerCase();
  if (!words) return [];
  const rank = ({ ticker, name }: StockEntry): number => {
    const code = ticker.toLowerCase();
    const company = name.toLowerCase();
    if (code === words) return 0;
    if (code.startsWith(words)) return 1;
    if (` ${company}`.includes(` ${words}`)) return 2;
    if (code.includes(words) || company.includes(words)) return 3;
    return 9;
  };
  return stocks
    .map((stock) => ({ stock, rank: rank(stock) }))
    .filter((found) => found.rank < 9)
    .sort((a, b) => a.rank - b.rank || a.stock.ticker.localeCompare(b.stock.ticker))
    .slice(0, limit)
    .map((found) => found.stock);
}
