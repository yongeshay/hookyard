"use client";

import { useEffect, useRef, useState } from "react";
import { formatInt, formatMoney } from "@/lib/data/derive";

/** A number that rolls up to its value. The value always comes from data. */
export function Num({
  value,
  kind = "int",
  className,
  from: start0 = 0,
}: {
  value: number;
  kind?: "int" | "money";
  className?: string;
  /** Real starting value to roll from on first show (default 0). Later changes roll from the previous value. */
  from?: number;
}) {
  const [shown, setShown] = useState(value);
  const from = useRef(start0);

  useEffect(() => {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const start = from.current;
    from.current = value;
    if (reduce || start === value) {
      const id = requestAnimationFrame(() => setShown(value));
      return () => cancelAnimationFrame(id);
    }
    const t0 = performance.now();
    const dur = 700;
    let raf = 0;
    const tick = (t: number) => {
      const k = Math.min(1, (t - t0) / dur);
      const eased = 1 - Math.pow(1 - k, 3);
      setShown(start + (value - start) * eased);
      if (k < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value]);

  const text = kind === "money" ? formatMoney(shown) : formatInt(shown);
  return (
    <span className={className ? `num ${className}` : "num"} aria-label={kind === "money" ? formatMoney(value) : formatInt(value)}>
      <span aria-hidden="true">{text}</span>
    </span>
  );
}
