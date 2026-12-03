"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type Load<T> = { state: "loading" } | { state: "error" } | { state: "ready"; value: T };

/**
 * Run `load` whenever `key` changes or `reload()` is called; stale responses
 * are dropped. A reload keeps showing the previous value until the new one
 * arrives, so buttons do not flicker away.
 */
export function useLoad<T>(load: () => Promise<T>, key: string): Load<T> & { reload: () => void } {
  const [result, setResult] = useState<Load<T>>({ state: "loading" });
  const [round, setRound] = useState(0);
  const lastKey = useRef(key);
  useEffect(() => {
    let alive = true;
    const sameKey = lastKey.current === key;
    lastKey.current = key;
    setResult((previous) => (sameKey && previous.state === "ready" ? previous : { state: "loading" }));
    load()
      .then((value) => alive && setResult({ state: "ready", value }))
      .catch(() => alive && setResult({ state: "error" }));
    return () => {
      alive = false;
    };
    // `load` is rebuilt every render; `key` and `round` identify the request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, round]);
  const reload = useCallback(() => setRound((value) => value + 1), []);
  return { ...result, reload };
}
