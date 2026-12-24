import { useMemo } from "react";
import { useAction } from "../../hooks/useAction";
import { useNow } from "../../hooks/useNow";
import { countdown, readEntries, removeEntry, timeLeft } from "../../lib/assistant";
import type { WidgetState } from "../../state/store";
import { HudPanel } from "../hud/Hud";
import { num } from "./format";

/** Laufende Timer mit Restzeit, dazu gestellte Wecker und Erinnerungen. */
export default function TimersWidget({ widget }: { widget: WidgetState }) {
  const now = useNow(1000);
  const { error, run } = useAction();
  const entries = readEntries(widget);
  const serverNow = num(widget.data.now);
  // Die Uhren von Server und Browser gehen selten gleich.
  const offset = useMemo(() => (serverNow === null ? 0 : serverNow - Date.now() / 1000), [serverNow]);

  return (
    <HudPanel title={widget.title} className="h-full">
      {error && (
        <p role="alert" className="mb-1 text-xs text-rose-400">
          {error}
        </p>
      )}
      {entries.length === 0 && (
        <p className="text-sm text-cyan-200/50">Nichts gestellt. Sag zum Beispiel „Timer auf 10 Minuten“.</p>
      )}
      <ul className="grid gap-2 text-sm">
        {entries.map((e) => {
          const left = timeLeft(e, now.getTime(), offset);
          return (
            <li key={e.id} className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="min-w-0 break-words text-cyan-100/90">{e.name}</span>
                  {e.kind === "timer" && (
                    <span className="hud-text-glow shrink-0 text-base text-cyan-50 tabular-nums">{countdown(left)}</span>
                  )}
                </div>
                {e.kind === "timer" ? (
                  <div className="mt-1 h-1 overflow-hidden rounded bg-cyan-400/15">
                    <div
                      className="h-full bg-cyan-300"
                      style={{ width: `${e.total > 0 ? Math.min(100, Math.max(0, (left / e.total) * 100)) : 0}%` }}
                    />
                  </div>
                ) : (
                  <div className="text-xs text-cyan-200/60">{e.when}</div>
                )}
                {e.left !== null && <div className="text-xs text-amber-300">pausiert</div>}
              </div>
              <button
                type="button"
                aria-label={`${e.name} löschen`}
                onClick={() => void run(removeEntry(e.id))}
                className="min-h-6 min-w-6 shrink-0 rounded border border-cyan-400/20 text-xs text-cyan-200/60 hover:border-rose-400 hover:text-rose-300"
              >
                ×
              </button>
            </li>
          );
        })}
      </ul>
    </HudPanel>
  );
}
