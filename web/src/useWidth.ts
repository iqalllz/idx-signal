import { useLayoutEffect, useRef, useState } from "react";

/**
 * The width of an element in pixels, kept up to date.
 * The drawings need it: stretching a finished SVG would also stretch its text.
 */
export function useWidth<T extends HTMLElement>(start = 343) {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(start);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => setWidth(element.clientWidth || start);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [start]);
  return [ref, width] as const;
}
