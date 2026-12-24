import { mdiDelete, mdiMagnify, mdiPencil, mdiPlay, mdiPlus } from "@mdi/js";
import { useState } from "react";
import { type QuickEdit, type QuickRow, api } from "../api";
import { message, useAdmin } from "../data";
import { ago, count } from "../format";
import { hrefFor } from "../route";
import StepsEditor, { resultsOf, slotsIn, useSources } from "../StepsEditor";
import {
  Button,
  Card,
  Dialog,
  EditorDialog,
  Empty,
  Labeled,
  Lines,
  Loading,
  Notice,
  PageTitle,
  Search,
  Switch,
  Toggle,
  linesOf,
} from "../ui";
import { useLoad } from "../useLoad";
import QuickBuiltinTab from "./QuickBuiltin";
import QuickChatTab from "./QuickChat";

const TABS = [
  ["eigene", "Eigene"],
  ["eingebaut", "Eingebaut"],
  ["claude", "Mit Claude bauen"],
] as const;

const EMPTY: QuickEdit = { name: "", phrases: [], replies: [], steps: [], creative: false };

export function Variants({ where, texts, reload }: { where: string; texts: string[]; reload: () => void }) {
  const { toast } = useAdmin();
  if (texts.length === 0) return null;
  const drop = async (text: string) => {
    try {
      await api.dropVariant(where, text);
    } catch (e) {
      toast(message(e), "error");
    }
    reload();
  };
  return (
    <div className="mt-2">
      <p className="text-sm text-[var(--adm-muted)]">Von der KI dazugeschrieben:</p>
      <ul className="mt-1 flex flex-wrap gap-2">
        {texts.map((t) => (
          <li key={t} className="adm-chip">
            {t}
            <button type="button" aria-label={`„${t}“ nicht mehr sagen`} onClick={() => void drop(t)}>
              ✕
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function QuickEditor({ entry, onClose, onSaved }: { entry: QuickRow | null; onClose: () => void; onSaved: () => void }) {
  const start = entry ?? EMPTY;
  const sources = useSources();
  const [name, setName] = useState(start.name);
  const [phrases, setPhrases] = useState(start.phrases.join("\n"));
  const [replies, setReplies] = useState(start.replies.join("\n"));
  const [steps, setSteps] = useState(start.steps);
  const [creative, setCreative] = useState(start.creative);
  const [error, setError] = useState<string | null>(null);
  const slots = slotsIn(phrases);
  const usable = [...slots, ...resultsOf(steps)];
  const body: QuickEdit = { name: name.trim(), phrases: linesOf(phrases), replies: linesOf(replies), steps, creative };
  const before: QuickEdit = {
    name: start.name,
    phrases: start.phrases,
    replies: start.replies,
    steps: start.steps,
    creative: start.creative,
  };

  const save = async () => {
    setError(null);
    if (body.phrases.length === 0) return setError("Schreib mindestens einen Satz, auf den Cat reagieren soll.");
    try {
      await (entry ? api.saveQuick(entry.id, body) : api.createQuick(body));
      onSaved();
      onClose();
    } catch (e) {
      setError(message(e));
    }
  };

  return (
    <EditorDialog
      title={entry ? `„${entry.name}“ bearbeiten` : "Neue Quick-Response"}
      dirty={JSON.stringify(body) !== JSON.stringify(before)}
      error={error}
      onClose={onClose}
      onSave={save}
    >
      <Labeled
        label="Wenn du sagst"
        hint="Ein Satz pro Zeile. (an|aus) steht für eins von beiden, [bitte] darf fehlen. Platzhalter: {zahl}, {text}, {geraet}, {raum}."
      >
        <Lines value={phrases} onChange={setPhrases} placeholder={"Filmabend\nZeit für einen Film"} />
      </Labeled>
      <Labeled
        label="Antwortet Cat"
        hint={`Eine Antwort pro Zeile, Cat wechselt ab.${usable.length ? ` Du kannst ${usable.map((s) => `{${s}}`).join(", ")} einsetzen.` : ""}`}
      >
        <Lines value={replies} onChange={setReplies} placeholder="Viel Spaß beim Film!" />
      </Labeled>
      <Toggle
        label="KI schreibt weitere Antworten dazu"
        hint="Das lokale Modell formuliert deine Antworten um, wenn es nichts zu tun hat. Die Reaktion bleibt sofort."
        on={creative}
        onChange={setCreative}
      />
      <section aria-label="Aktionen">
        <h3 className="mb-2 text-sm font-medium">Und tut dabei (optional)</h3>
        <StepsEditor steps={steps} onChange={setSteps} sources={sources} slots={slots} />
      </section>
      <Labeled label="Name (optional)">
        <input className="adm-input" maxLength={60} value={name} onChange={(e) => setName(e.target.value)} />
      </Labeled>
    </EditorDialog>
  );
}

/** Zeigt, welche der drei Stufen einen Satz beantworten würde. */
function SentenceTest() {
  const [text, setText] = useState("");
  const [result, setResult] = useState<{ stage: "quick" | "ki"; by: string; detail: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = async () => {
    if (!text.trim()) return;
    setError(null);
    try {
      setResult(await api.testQuick(text.trim()));
    } catch (e) {
      setResult(null);
      setError(message(e));
    }
  };
  return (
    <Card title="Satz ausprobieren">
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void run();
        }}
      >
        <input
          aria-label="Satz"
          className="adm-input !w-auto min-w-0 flex-1"
          maxLength={300}
          placeholder="Mach das Flurlicht an"
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setResult(null);
          }}
        />
        <Button type="submit" icon={mdiMagnify}>
          Wer antwortet?
        </Button>
      </form>
      {result && (
        <p role="status" className="mt-3 [overflow-wrap:anywhere]">
          <strong className={result.stage === "quick" ? "text-[var(--adm-ok)]" : "text-[var(--adm-on)]"}>
            {result.stage === "quick" ? "Sofort: " : "Nachdenken: "}
          </strong>
          {result.by}
          {result.detail && <span className="text-[var(--adm-muted)]">. {result.detail}</span>}
        </p>
      )}
      {error && (
        <div className="mt-3">
          <Notice>{error}</Notice>
        </div>
      )}
      <p className="mt-2 text-sm text-[var(--adm-muted)]">Es wird nichts geschaltet.</p>
    </Card>
  );
}

function Own({ entries, reload }: { entries: QuickRow[]; reload: () => void }) {
  const { toast } = useAdmin();
  const [edit, setEdit] = useState<QuickRow | "new" | null>(null);
  const [remove, setRemove] = useState<QuickRow | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const needle = query.trim().toLowerCase();
  const shown = entries.filter((e) =>
    [e.name, ...e.phrases, ...e.replies].some((t) => t.toLowerCase().includes(needle)),
  );

  const act = async (entry: QuickRow, action: () => Promise<unknown>) => {
    setBusy(entry.id);
    try {
      const result = (await action()) as { message?: string };
      if (result.message) toast(result.message);
    } catch (e) {
      toast(message(e), "error");
    }
    setBusy(null);
    reload();
  };

  return (
    <>
      <SentenceTest />
      <div className="flex flex-wrap items-center gap-2">
        {entries.length > 5 && <Search label="Einträge durchsuchen" value={query} onChange={setQuery} />}
        <Button tone="primary" icon={mdiPlus} onClick={() => setEdit("new")}>
          Neue Quick-Response
        </Button>
      </div>
      {entries.length === 0 && (
        <Card>
          <Empty>
            Noch keine eigenen Sätze. Lege einen an, oder beschreibe Claude unter „Mit Claude bauen“, was passieren
            soll.
          </Empty>
        </Card>
      )}
      {entries.length > 0 && shown.length === 0 && (
        <Card>
          <Empty>Nichts gefunden.</Empty>
        </Card>
      )}
      {shown.map((e) => (
        <Card
          key={e.id}
          title={e.name}
          action={
            <div className="flex items-center gap-2">
              <Switch
                on={e.enabled}
                label={`${e.name} aktiv`}
                disabled={busy !== null}
                onChange={(on) => void act(e, () => api.enableQuick(e.id, on))}
              />
              <Button icon={mdiPencil} label={`${e.name} bearbeiten`} onClick={() => setEdit(e)} />
              <Button icon={mdiDelete} label={`${e.name} löschen`} onClick={() => setRemove(e)} />
            </div>
          }
        >
          <EntryBody phrases={e.phrases} replies={e.replies} does={e.does} />
          <Variants where={e.id} texts={e.variants} reload={reload} />
          <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
            <span className="text-sm text-[var(--adm-muted)]">
              {e.origin === "claude" ? "Mit Claude gebaut, " : ""}
              {e.last_used === null ? "noch nie benutzt" : `${count(e.uses, "Mal", "Mal")} benutzt, zuletzt ${ago(e.last_used)}`}
            </span>
            {!e.needs_value && (
              <Button
                icon={mdiPlay}
                label={`${e.name} ausführen`}
                disabled={!e.enabled || busy !== null}
                onClick={() => void act(e, () => api.runQuick(e.id))}
              >
                {busy === e.id ? "Läuft …" : "Ausführen"}
              </Button>
            )}
          </div>
        </Card>
      ))}
      {edit && <QuickEditor entry={edit === "new" ? null : edit} onClose={() => setEdit(null)} onSaved={reload} />}
      {remove && (
        <Dialog
          title="Quick-Response löschen"
          onClose={() => setRemove(null)}
          footer={
            <>
              <Button onClick={() => setRemove(null)}>Behalten</Button>
              <Button
                tone="danger"
                onClick={() => {
                  setRemove(null);
                  void act(remove, () => api.deleteQuick(remove.id));
                }}
              >
                Löschen
              </Button>
            </>
          }
        >
          <p>„{remove.name}“ wird gelöscht. Danach antwortet auf diese Sätze wieder die KI.</p>
        </Dialog>
      )}
    </>
  );
}

export function EntryBody({ phrases, replies, does }: { phrases: string[]; replies: string[]; does: string[] }) {
  return (
    <div className="grid gap-2 [overflow-wrap:anywhere]">
      <ul aria-label="Sätze" className="flex flex-wrap gap-2">
        {phrases.map((p) => (
          <li key={p} className="adm-chip">
            {p}
          </li>
        ))}
      </ul>
      {replies.length > 0 && <p>Cat: {replies.map((r) => `„${r}“`).join(" oder ")}</p>}
      {does.length > 0 && (
        <ol className="list-decimal pl-5">
          {does.map((d, i) => (
            <li key={i}>{d}</li>
          ))}
        </ol>
      )}
    </div>
  );
}

export default function QuickResponses({ query }: { query: URLSearchParams }) {
  const { connected } = useAdmin();
  const { data, error, reload, setData } = useLoad(api.quick, [connected]);
  const tab = TABS.find(([key]) => key === query.get("ansicht"))?.[0] ?? "eigene";
  return (
    <>
      <PageTitle
        title="Quick-Response"
        intro="Feste Sätze, auf die Cat sofort reagiert. Was hier nicht passt, beantwortet das lokale Modell, und was das nicht kann, Claude."
      />
      <nav aria-label="Ansicht" className="adm-tabs mb-4">
        {TABS.map(([key, label]) => (
          <a key={key} href={hrefFor("quick", { ansicht: key })} aria-current={tab === key ? "page" : undefined}>
            {label}
          </a>
        ))}
      </nav>
      <div className="grid gap-4">
        {error && <Notice>{error}</Notice>}
        {data && !data.enabled && (
          <Notice tone="info">
            Quick-Response ist ausgeschaltet. Einschalten kannst du sie unter{" "}
            <a className="underline" href={hrefFor("einstellungen")}>
              Einstellungen
            </a>
            .
          </Notice>
        )}
        {!data && !error && <Loading />}
        {data && tab === "eigene" && <Own entries={data.entries} reload={() => void reload()} />}
        {data && tab === "eingebaut" && (
          <QuickBuiltinTab
            builtin={data.builtin}
            reload={() => void reload()}
            onSaved={(builtin) => setData({ ...data, builtin })}
          />
        )}
        {tab === "claude" && <QuickChatTab onChanged={() => void reload()} />}
      </div>
    </>
  );
}
