import { useEffect } from "react";
import { useAction } from "../hooks/useAction";
import { readRinging, silence } from "../lib/assistant";
import { startRinging } from "../lib/ringtone";
import type { WidgetState } from "../state/store";

/** Klingelt etwas, steht hier der große Stopp-Knopf. Ohne Lautsprecher im Haus gibt der Browser den Ton. */
export default function RingBanner({ widget }: { widget?: WidgetState }) {
  const ringing = readRinging(widget);
  const sound = ringing.some((r) => r.browser);
  const { error, run } = useAction();

  useEffect(() => (sound ? startRinging() : undefined), [sound]);

  if (ringing.length === 0) return null;
  return (
    <div
      role="alert"
      className="flex items-center justify-between gap-4 border-b border-amber-300/50 bg-amber-950/90 px-4 py-2 text-amber-100"
    >
      <span className="min-w-0 break-words">
        {ringing.map((r) => r.text).join(" ")}
        {error && <span className="block text-sm text-rose-300">{error}</span>}
      </span>
      <button
        type="button"
        onClick={() => void run(silence())}
        className="min-h-11 shrink-0 rounded-xl bg-amber-300 px-5 font-semibold text-slate-950 active:scale-95"
      >
        Stopp
      </button>
    </div>
  );
}
