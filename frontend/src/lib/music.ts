import { call } from "../admin/api";

/** Fernbedienung für den Musik-Player (docs/music.md), Gegenstück zu backend/src/cat/api_music.py. */
export type MusicAction = "play" | "pause" | "next" | "previous";

export interface MusicHit {
  kind: "songs" | "albums" | "playlists" | "artists" | "stations";
  id: string;
  title: string;
  artist: string;
}

export const musicApi = {
  control: (action: MusicAction) => call<unknown>("POST", "/api/music/control", { action }),
  search: (term: string) => call<MusicHit[]>("GET", `/api/music/search?term=${encodeURIComponent(term)}`),
  playlists: () => call<MusicHit[]>("GET", "/api/music/playlists"),
  play: ({ kind, id, title }: MusicHit) => call<unknown>("POST", "/api/music/play", { kind, id, title }),
  volume: (volume: number) => call<unknown>("POST", "/api/music/volume", { volume }),
};
