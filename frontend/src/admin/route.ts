import { useCallback, useEffect, useState } from "react";

/**
 * Die Verwaltung liegt unter `#/verwaltung/<Seite>?<Filter>`. Der Hash braucht keine Regel im
 * Webserver, Zurück-Knopf und Lesezeichen funktionieren trotzdem.
 */
export const ADMIN_HASH = "#/verwaltung";

export const PAGES = [
  "uebersicht",
  "geraete",
  "raeume",
  "szenarien",
  "automationen",
  "quick",
  "skills",
  "skripte",
  "satelliten",
  "gelerntes",
  "einstellungen",
  "fehlerhilfe",
  "protokoll",
  "system",
] as const;
export type Page = (typeof PAGES)[number];

export interface AdminRoute {
  page: Page;
  query: URLSearchParams;
}

/** null = keine Verwaltungsadresse, also Chat und Arbeitsraum. */
export function parseRoute(hash: string): AdminRoute | null {
  const [path = "", query = ""] = hash.split("?");
  if (path !== ADMIN_HASH && !path.startsWith(`${ADMIN_HASH}/`)) return null;
  const name = path.slice(ADMIN_HASH.length + 1);
  const page = PAGES.find((p) => p === name) ?? "uebersicht";
  return { page, query: new URLSearchParams(query) };
}

export function hrefFor(page: Page, query: Record<string, string> = {}): string {
  const text = new URLSearchParams(query).toString();
  return `${ADMIN_HASH}/${page}${text ? `?${text}` : ""}`;
}

export function useAdminRoute(): AdminRoute | null {
  const [hash, setHash] = useState(() => window.location.hash);
  const update = useCallback(() => setHash(window.location.hash), []);
  useEffect(() => {
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, [update]);
  return parseRoute(hash);
}
