import { useEffect, useRef, useState } from "react";

/** The width an element has on the page, so a chart is drawn at its real size and its text never shrinks. */
export function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!ref.current) return;
    const seen = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    seen.observe(ref.current);
    return () => seen.disconnect();
  }, []);
  return [ref, width] as const;
}
