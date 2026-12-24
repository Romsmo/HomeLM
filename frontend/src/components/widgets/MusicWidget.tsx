import { mdiPause, mdiPlay, mdiSkipNext, mdiSkipPrevious } from "@mdi/js";
import { useEffect, useState } from "react";
import { Icon } from "../../admin/ui";
import { useAction } from "../../hooks/useAction";
import { type MusicAction, musicApi } from "../../lib/music";
import type { WidgetState } from "../../state/store";
import { HudPanel } from "../hud/Hud";
import { num } from "./format";

const text = (value: unknown): string => (typeof value === "string" ? value : "");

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
    </HudPanel>
  );
}
