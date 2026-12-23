import { createContext, useContext } from "react";
import type { WidgetState } from "../state/store";
import type { AdminDevice, EspDevice, Overview, SatelliteRow } from "./api";

/** Was mehrere Seiten der Verwaltung brauchen. */
export interface AdminData {
  connected: boolean;
  devices: AdminDevice[] | null;
  devicesError: string | null;
  reloadDevices: () => Promise<void>;
  satellites: SatelliteRow[];
  satelliteError: string | null;
  reloadSatellites: () => Promise<void>;
  /** null: noch nicht geladen, oder dieses Backend kennt keine Echo Dots. */
  echoDots: { devices: EspDevice[]; error: string | null } | null;
  echoDotsError: string | null;
  reloadEchoDots: () => Promise<void>;
  overview: Overview | null;
  overviewError: string | null;
  reloadOverview: () => Promise<void>;
  system: WidgetState | undefined;
  command: (device: AdminDevice, command: string) => void;
  /** Kurze Rückmeldung unten im Bild. */
  toast: (text: string, tone?: "info" | "error") => void;
  rooms: string[];
}

export const AdminContext = createContext<AdminData | null>(null);

export function useAdmin(): AdminData {
  const value = useContext(AdminContext);
  if (!value) throw new Error("useAdmin außerhalb der Verwaltung");
  return value;
}

export function message(error: unknown): string {
  return error instanceof Error ? error.message : "Das hat nicht geklappt.";
}
