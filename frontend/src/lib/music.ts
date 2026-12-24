import { call } from "../admin/api";

/** Musik (docs/music.md), Gegenstück zu backend/src/cat/api_music.py. */
export interface Amp {
  /** Leer bei einer neuen Anlage, dann vergibt das Backend die Kennung. */
  id: string;
  name: string;
  host: string;
  room: string;
  mode: "auto" | "1" | "1auth" | "2";
  start_volume: number;
  max_volume: number;
}

export interface MusicConfig {
  amps: Amp[];
  /** ECHO oder die Kennung einer Anlage. */
  default: string;
  /** Raum des Echos zu Ausgabe, nur Abweichungen vom Standard. */
  rooms: Record<string, string>;
}

/** Der Echo, mit dem gerade gesprochen wird. */
export const ECHO = "echo";

export interface MusicStatus {
  /** null: Der Player ist gerade zu, der Stand ist dann nicht bekannt. */
  signed_in?: boolean | null;
  title?: string;
  artist?: string;
  playing: boolean;
  volume: number | null;
  error?: string | null;
}

export interface MusicOverview {
  enabled: boolean;
  reachable: boolean;
  status: MusicStatus;
  place: string;
  error: string | null;
  config: MusicConfig;
  echo_rooms: string[];
  /** Die Anmeldung bei Apple geht nur über https. */
  secure: boolean;
}

export type MusicAction = "play" | "pause" | "next" | "previous";

export type LoginInput =
  | { type: "click"; x: number; y: number }
  | { type: "scroll"; x: number; y: number; dy: number }
  | { type: "text"; text: string }
  | { type: "key"; key: string }
  | { type: "reload" };

export const LOGIN_PICTURE = "/api/music/login/picture";

export const musicApi = {
  overview: () => call<MusicOverview>("GET", "/api/music"),
  saveConfig: (config: MusicConfig) => call<MusicConfig>("PUT", "/api/music/config", config),
  play: (text: string) => call<{ message: string }>("POST", "/api/music/play", { text }),
  control: (action: MusicAction) => call<unknown>("POST", "/api/music/control", { action }),
  volume: (volume: number) => call<unknown>("POST", "/api/music/volume", { volume }),
  output: (output: string) => call<unknown>("POST", "/api/music/output", { output }),
  loginOpen: () => call<{ signed_in: boolean | null }>("POST", "/api/music/login/open"),
  loginInput: (input: LoginInput) => call<unknown>("POST", "/api/music/login/input", input),
  loginClose: () => call<unknown>("POST", "/api/music/login/close"),
  signOut: () => call<unknown>("POST", "/api/music/sign-out"),
  openhabFiles: () => call<{ things: string; items: string }>("GET", "/api/music/openhab-files"),
};
