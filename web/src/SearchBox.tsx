import { type KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { load } from "./data";
import { stockLink, useRouter } from "./router";
import { findStocks } from "./findStocks";
import type { StockEntry } from "./types";

/** The search box in the header: type a ticker or a name, pick with keys or a tap. */
export function SearchBox() {
  const { go } = useRouter();
  const [stocks, setStocks] = useState<StockEntry[]>([]);
  const [typed, setTyped] = useState("");
  const [open, setOpen] = useState(false);
  const [marked, setMarked] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const id = useId();
  const found = findStocks(stocks, typed);
  const showing = open && typed.trim() !== "";

  // "/" jumps to the box, unless something is being typed elsewhere.
  useEffect(() => {
    const press = (event: globalThis.KeyboardEvent) => {
      const inField = event.target instanceof Element && event.target.closest("input, select");
      if (event.key !== "/" || inField) return;
      event.preventDefault();
      input.current?.focus();
    };
    document.addEventListener("keydown", press);
    return () => document.removeEventListener("keydown", press);
  }, []);

  const start = () => {
    setOpen(true);
    // The list is only loaded once someone wants to search.
    load<StockEntry[]>("stocks.json").then(setStocks, () => {});
  };
  const pick = (stock: StockEntry | undefined) => {
    if (!stock) return;
    setTyped("");
    setOpen(false);
    input.current?.blur();
    go(stockLink(stock));
  };
  const key = (event: KeyboardEvent) => {
    if (event.key === "ArrowDown") setMarked((n) => Math.min(n + 1, found.length - 1));
    else if (event.key === "ArrowUp") setMarked((n) => Math.max(n - 1, 0));
    else if (event.key === "Enter") pick(found[marked]);
    else if (event.key === "Escape") setOpen(false);
    else return;
    event.preventDefault();
  };

  return (
    <div className="search">
      <input
        ref={input}
        type="text"
        role="combobox"
        aria-label="Search a stock"
        aria-expanded={showing}
        aria-controls={`${id}-list`}
        aria-activedescendant={showing && found[marked] ? `${id}-${marked}` : undefined}
        aria-autocomplete="list"
        autoComplete="off"
        autoCapitalize="characters"
        spellCheck={false}
        placeholder="Search a stock"
        value={typed}
        onFocus={start}
        onBlur={() => setOpen(false)}
        onKeyDown={key}
        onChange={(event) => {
          setTyped(event.target.value);
          setMarked(0);
          setOpen(true);
        }}
      />
      {showing && (
        <ul id={`${id}-list`} role="listbox" aria-label="Stocks">
          {found.map((stock, index) => (
            <li
              key={stock.ticker}
              id={`${id}-${index}`}
              role="option"
              aria-selected={index === marked}
              onPointerEnter={() => setMarked(index)}
              // Before the box loses focus, which would close the list first.
              onPointerDown={(event) => {
                event.preventDefault();
                pick(stock);
              }}
            >
              <strong>{stock.ticker}</strong>
              <span>{stock.name}</span>
            </li>
          ))}
          {found.length === 0 && stocks.length > 0 && (
            <li className="nothing">No stock with that ticker or name.</li>
          )}
        </ul>
      )}
    </div>
  );
}
