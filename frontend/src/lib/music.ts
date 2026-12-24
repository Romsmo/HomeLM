import { call } from "../admin/api";

/** Fernbedienung für den Musik-Player (docs/music.md), Gegenstück zu backend/src/cat/api_music.py. */
export type MusicAction = "play" | "pause" | "next" | "previous";

export const musicApi = {
  control: (action: MusicAction) => call<unknown>("POST", "/api/music/control", { action }),
  volume: (volume: number) => call<unknown>("POST", "/api/music/volume", { volume }),
};
