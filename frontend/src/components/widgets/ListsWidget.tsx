import { type FormEvent, useState } from "react";
import { useAction } from "../../hooks/useAction";
import { addItem, readLists, removeItem } from "../../lib/assistant";
import type { WidgetState } from "../../state/store";
import { HudPanel } from "../hud/Hud";

const SHOPPING = "Einkaufsliste";

/** Einkaufs-, Aufgaben- und eigene Listen: abhaken und ergänzen. */
export default function ListsWidget({ widget }: { widget: WidgetState }) {
  const lists = readLists(widget);
  const [picked, setPicked] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const { error, run } = useAction();
  const list = lists.find((l) => l.name === picked) ?? lists[0];
  const name = list?.name ?? SHOPPING;

  async function add(event: FormEvent) {
    event.preventDefault();
    const item = draft.trim();
    if (item && (await run(addItem(name, item)))) setDraft("");
  }

  return (
    <HudPanel title={widget.title} className="h-full">
      {lists.length > 1 && (
        <div role="tablist" aria-label="Listen" className="mb-1.5 flex flex-wrap gap-1">
          {lists.map((l) => (
            <button
              key={l.name}
              type="button"
              role="tab"
              aria-selected={l.name === name}
              onClick={() => setPicked(l.name)}
              className={`rounded px-1.5 py-0.5 text-[0.7rem] ${
                l.name === name ? "bg-cyan-400/15 text-cyan-100" : "text-cyan-200/55 hover:text-cyan-100"
              }`}
            >
              {l.name} ({l.items.length})
            </button>
          ))}
        </div>
      )}
      {error && (
        <p role="alert" className="mb-1 text-xs text-rose-400">
          {error}
        </p>
      )}
      <ul aria-label={name} className="grid gap-0.5 text-sm">
        {(list?.items ?? []).map((item) => (
          <li key={item}>
            <label className="flex min-h-6 cursor-pointer items-start gap-2 text-cyan-100/90 hover:text-cyan-50">
              <input
                type="checkbox"
                checked={false}
                onChange={() => void run(removeItem(name, item))}
                className="mt-1 accent-cyan-300"
              />
              <span className="min-w-0 break-words">{item}</span>
            </label>
          </li>
        ))}
      </ul>
      <form onSubmit={add} className="mt-1.5 flex gap-1.5">
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          maxLength={120}
          aria-label={`Neuer Eintrag für ${name}`}
          placeholder={`${name} ergänzen`}
          className="min-w-0 flex-1 rounded border border-cyan-400/20 bg-black/40 px-2 py-1 text-xs text-cyan-50 outline-none focus:border-cyan-300"
        />
        <button type="submit" disabled={!draft.trim()} className="hud-btn rounded-md px-2 text-xs disabled:opacity-40">
          Dazu
        </button>
      </form>
    </HudPanel>
  );
}
