import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

/** Fetch an admin endpoint; returns [data, reload, error]. Optionally re-polls every `pollMs`. */
export function useLoad<T>(path: string | null, pollMs?: number): [T | null, () => Promise<void>, string] {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");

  const reload = useCallback(async () => {
    if (!path) return;
    try {
      setData(await api<T>(path));
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [path]);

  useEffect(() => {
    setData(null);
    reload();
    if (!pollMs) return;
    const timer = setInterval(reload, pollMs);
    return () => clearInterval(timer);
  }, [reload, pollMs]);

  return [data, reload, error];
}
