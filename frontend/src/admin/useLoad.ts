import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Lädt Daten und lädt sie neu, sobald sich `keys` ändert (z. B. nach einer Wiederverbindung).
 * Beim Neuladen bleibt der alte Stand sichtbar; eine überholte Antwort wird verworfen.
 */
export function useLoad<T>(load: () => Promise<T>, keys: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = useRef(0);
  const loadRef = useRef(load);
  loadRef.current = load;

  const reload = useCallback(async () => {
    const mine = ++run.current;
    try {
      const next = await loadRef.current();
      if (mine !== run.current) return;
      setData(next);
      setError(null);
    } catch (e) {
      if (mine === run.current) setError(e instanceof Error ? e.message : "Laden fehlgeschlagen.");
    }
  }, []);

  useEffect(() => {
    void reload();
    return () => {
      run.current++;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `keys` bestimmt der Aufrufer
  }, [reload, ...keys]);

  return { data, error, reload, setData };
}
