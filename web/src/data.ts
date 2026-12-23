import { use } from "react";

const files = new Map<string, Promise<unknown>>();

async function read(file: string): Promise<unknown> {
  // no-cache: ask the server whether a newer file is there.
  const response = await fetch(`/data/${file}`, { cache: "no-cache" });
  if (!response.ok) throw new Error(`${file}: ${response.status}`);
  return response.json();
}

/** Start loading a file, once. Calling it early makes the next page open at once. */
export function load<T>(file: string): Promise<T> {
  let promise = files.get(file);
  if (!promise) {
    promise = read(file);
    // A failed file may be asked for again.
    promise.catch(() => files.delete(file));
    files.set(file, promise);
  }
  return promise as Promise<T>;
}

/**
 * The contents of a data file. While it loads, React waits: it keeps the page
 * that is on screen, or shows the nearest <Suspense> message on a first visit.
 */
export function useData<T>(file: string): T {
  return use(load<T>(file));
}
