import { mdiPause, mdiPlay, mdiSkipNext, mdiSkipPrevious } from "@mdi/js";
import { type FormEvent, useEffect, useState } from "react";
import { Icon } from "../../admin/ui";
import { useAction } from "../../hooks/useAction";
import { type MusicAction, type MusicHit, musicApi } from "../../lib/music";
import type { WidgetState } from "../../state/store";
import { HudPanel } from "../hud/Hud";
import { num } from "./format";

const text = (value: unknown): string => (typeof value === "string" ? value : "");

const KINDS: Record<MusicHit["kind"], string> = {
  songs: "Titel",
  albums: "Album",
  playlists: "Playlist",
  artists: "Künstler",
  stations: "Station",
};

const BUTTON =
  "rounded border border-cyan-400/20 px-2 py-1 text-xs text-cyan-100 hover:border-cyan-300 disabled:opacity-50";

/** Suche in Apple Music und in der eigenen Mediathek, ein Klick spielt den Treffer. */
function MusicSearch({ run }: { run: (action: Promise<void>) => Promise<boolean> }) {
  const [term, setTerm] = useState("");
  const [hits, setHits] = useState<MusicHit[] | null>(null);
  const [busy, setBusy] = useState(false);

  const wait = async (work: Promise<void>) => {
    setBusy(true);
    await run(work);
    setBusy(false);
  };
  const find = (e: FormEvent) => {
    e.preventDefault();
    if (term.trim()) void wait(musicApi.search(term.trim()).then(setHits));
  };

  return (
    <div className="mt-3 border-t border-cyan-400/10 pt-2">
      <form onSubmit={find} className="flex flex-wrap gap-2">
        <input
          type="search"
          aria-label="Musik suchen"
          placeholder="Titel, Künstler, Playlist"
          maxLength={120}
          value={term}
          onChange={(e) => setTerm(e.target.value)}
          className="min-w-0 flex-[1_1_8rem] rounded border border-cyan-400/20 bg-transparent px-2 py-1 text-xs text-cyan-50 placeholder:text-cyan-200/50"
        />
        <button type="submit" disabled={busy} className={BUTTON}>
          Suchen
        </button>
        <button type="button" disabled={busy} onClick={() => void wait(musicApi.playlists().then(setHits))} className={BUTTON}>
          Meine Playlists
        </button>
      </form>
      {busy && <p className="mt-2 text-xs text-cyan-200/70">Einen Moment …</p>}
      {!busy && hits?.length === 0 && <p className="mt-2 text-xs text-cyan-200/70">Nichts gefunden.</p>}
      {hits && hits.length > 0 && (
        <ul aria-label="Treffer" className="mt-2 space-y-1">
          {hits.map((hit) => (
            <li key={`${hit.kind}:${hit.id}`}>
              <button
                type="button"
                disabled={busy}
                aria-label={`${hit.title} abspielen`}
                onClick={() => void wait(musicApi.play(hit).then(() => undefined))}
                className="w-full rounded px-1 py-1 text-left hover:bg-cyan-400/10 disabled:opacity-50"
              >
                <span className="block text-xs break-words text-cyan-50">{hit.title}</span>
                <span className="block text-[11px] break-words text-cyan-200/70">
                  {[KINDS[hit.kind], hit.artist].filter(Boolean).join(", ")}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Was gerade läuft und wo, mit den wichtigsten Tasten. */
export default function MusicWidget({ widget }: { widget: WidgetState }) {
  const { error, run } = useAction();
  const { data } = widget;
  const playing = data.playing === true;
  const title = text(data.title);
  const reported = num(data.volume);
  const [volume, setVolume] = useState(reported ?? 0);
  useEffect(() => {
    if (reported !== null) setVolume(reported);
  }, [reported]);

  const act = (action: MusicAction) => void run(musicApi.control(action).then(() => undefined));
  const commit = () => {
    if (reported === null || Math.round(volume) === Math.round(reported)) return;
    void run(musicApi.volume(volume).then(() => undefined)).then((ok) => {
      if (!ok) setVolume(reported);
    });
  };
  const problem = error ?? (text(data.error) || null);
  const place = text(data.place);

  return (
    <HudPanel title={widget.title} className="h-full">
      {problem && (
        <p role="alert" className="mb-1 text-xs text-rose-400">
          {problem}
        </p>
      )}
      <p className="text-sm break-words text-cyan-50">{title || "Gerade läuft nichts."}</p>
      {text(data.artist) && <p className="text-xs break-words text-cyan-200/70">{text(data.artist)}</p>}
      {title && place && <p className="text-xs text-cyan-200/60">{playing ? `läuft: ${place}` : `angehalten: ${place}`}</p>}
      <div className="mt-2 flex gap-2">
        {(
          [
            ["previous", "Vorheriger Titel", mdiSkipPrevious],
            [playing ? "pause" : "play", playing ? "Pause" : "Weiterspielen", playing ? mdiPause : mdiPlay],
            ["next", "Nächster Titel", mdiSkipNext],
          ] as const
        ).map(([action, label, icon]) => (
          <button
            key={label}
            type="button"
            aria-label={label}
            title={label}
            onClick={() => act(action)}
            className="grid h-9 w-9 place-items-center rounded border border-cyan-400/20 text-cyan-100 hover:border-cyan-300"
          >
            <Icon path={icon} size={20} />
          </button>
        ))}
      </div>
      {reported !== null && (
        <input
          type="range"
          aria-label="Lautstärke"
          min={0}
          max={100}
          value={Math.round(volume)}
          onChange={(e) => setVolume(Number(e.target.value))}
          onPointerUp={commit}
          onKeyUp={commit}
          onBlur={commit}
          className="mt-2 w-full accent-cyan-300"
        />
      )}
      <MusicSearch run={run} />
    </HudPanel>
  );
}
