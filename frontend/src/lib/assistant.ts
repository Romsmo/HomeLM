import type { WidgetState } from "../state/store";

/** Timer, Wecker, Erinnerungen und Listen (docs/assistant.md). Die Daten kommen als Widget-Updates. */
export interface ClockEntry {
  id: string;
  kind: "timer" | "alarm" | "reminder" | "switch";
  name: string;
  /** "morgen um 7 Uhr", bei Timern leer. `switch`: geplante Schaltung. */
  when: string;
  /** Unixzeit, null bei pausiertem Timer. */
  due: number | null;
  left: number | null;
  total: number;
  room: string | null;
}

export interface Ringing {
  id: string;
  text: string;
  /** Kein Lautsprecher verbunden: Der Browser gibt den Ton. */
  browser: boolean;
}

export interface CatList {
  name: string;
  items: string[];
}

const rows = <T>(value: unknown): T[] => (Array.isArray(value) ? (value as T[]) : []);

export const readEntries = (w?: WidgetState): ClockEntry[] => rows(w?.data.entries);
export const readRinging = (w?: WidgetState): Ringing[] => rows(w?.data.ringing);
export const readLists = (w?: WidgetState): CatList[] => rows(w?.data.lists);

/** 65 -> "1:05", 3725 -> "1:02:05" */
export function countdown(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  const pad = (n: number) => String(n).padStart(2, "0");
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h > 0 ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}

/** Restzeit eines Timers. `offset`: Uhr des Servers minus Uhr dieses Geräts. */
export function timeLeft(entry: ClockEntry, nowMs: number, offset: number): number {
  if (entry.left !== null) return entry.left;
  return entry.due === null ? 0 : entry.due - nowMs / 1000 - offset;
}

async function call(path: string, method: string, body?: unknown): Promise<void> {
  const resp = await fetch(`/api/assistant/${path}`, {
    method,
    credentials: "same-origin",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  // 404: inzwischen weg. Der neue Stand kommt ohnehin als Update.
  if (!resp.ok && resp.status !== 404) {
    throw new Error(resp.status === 401 ? "Bitte erneut anmelden." : `Fehler ${resp.status}`);
  }
}

export const removeEntry = (id: string) => call(`clock/${encodeURIComponent(id)}`, "DELETE");
export const silence = () => call("silence", "POST");
export const removeItem = (list: string, item: string) => call("lists/remove", "POST", { list, item });
export const addItem = (list: string, item: string) => call("lists/add", "POST", { list, item });
