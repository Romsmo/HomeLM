import { useCallback, useState } from "react";

/** Führt eine Aktion aus und merkt sich die Fehlermeldung für die Anzeige. */
export function useAction() {
  const [error, setError] = useState<string | null>(null);
  const run = useCallback(async (action: Promise<void>): Promise<boolean> => {
    try {
      await action;
      setError(null);
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Das hat nicht geklappt.");
      return false;
    }
  }, []);
  return { error, run };
}
