// For the tests: a page as the words someone reads. No browser needed.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

export function readerText(page: ReactNode): string {
  return renderToStaticMarkup(page)
    .replace(/<svg.*?<\/svg>/gs, "") // the drawings
    .replace(/<[^>]+>/g, " ") // the tags
    .replace(/\s+/g, " ")
    .replace(/ ([.,:;)])/g, "$1")
    .replaceAll("&quot;", '"')
    .replaceAll("&#x27;", "'");
}
