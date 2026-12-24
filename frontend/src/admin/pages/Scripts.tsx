import { mdiDelete, mdiPencil, mdiPlay, mdiPlus } from "@mdi/js";
import { useEffect, useState } from "react";
import { type ScriptEdit, type ScriptParam, type ScriptRow, type ScriptTrial, api } from "../api";
import { message, useAdmin } from "../data";
import { Button, Card, CodeInput, Dialog, EditorDialog, Empty, Labeled, Loading, Notice, PageTitle } from "../ui";
import { useLoad } from "../useLoad";

const START = `import random

def main(seiten: int = 6):
    wurf = random.randint(1, seiten)
    return f"Du hast eine {wurf} gewürfelt."
`;

const KIND: Record<ScriptParam["kind"], string> = { text: "Text", zahl: "Zahl", janein: "ja oder nein" };

function describe(p: ScriptParam): string {
  return `${p.name} (${KIND[p.kind]}${p.required ? "" : `, sonst ${p.default || "leer"}`})`;
}

function ScriptEditor({ script, onClose, onSaved }: { script: ScriptRow | null; onClose: () => void; onSaved: () => void }) {
  const [draft, setDraft] = useState<ScriptEdit>({
    name: script?.name ?? "",
    description: script?.description ?? "",
    code: script?.code ?? START,
  });
  const [start] = useState(draft);
  const [params, setParams] = useState<ScriptParam[]>(script?.params ?? []);
  const [problem, setProblem] = useState<string | null>(null);
  const [args, setArgs] = useState<Record<string, string>>({});
  const [trial, setTrial] = useState<ScriptTrial | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Übergabewerte beim Tippen aus dem Code lesen (er wird dabei nicht ausgeführt)
  useEffect(() => {
    let stale = false;
    const timer = setTimeout(() => {
      if (!draft.code.trim()) return;
      api.scriptParams(draft.code).then(
        (r) => {
          if (stale) return;
          setProblem(r.error);
          if (!r.error) setParams(r.params);
        },
        () => undefined,
      );
    }, 400);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [draft.code]);

  const run = async () => {
    setRunning(true);
    setError(null);
    try {
      const given = Object.fromEntries(params.filter((p) => args[p.name]).map((p) => [p.name, args[p.name] ?? ""]));
      setTrial(await api.runScript(draft.code, given));
    } catch (e) {
      setError(message(e));
    }
    setRunning(false);
  };

  return (
    <EditorDialog
      title={script ? `„${script.name}“ bearbeiten` : "Neues Python-Skript"}
      dirty={JSON.stringify(draft) !== JSON.stringify(start)}
      error={error}
      onClose={onClose}
      onSave={async () => {
        setError(null);
        try {
          await (script ? api.saveScript(script.id, draft) : api.createScript(draft));
          onSaved();
          onClose();
        } catch (e) {
          setError(message(e));
        }
      }}
    >
      <Labeled label="Name">
        <input
          className="adm-input"
          required
          maxLength={60}
          value={draft.name}
          onChange={(e) => setDraft({ ...draft, name: e.target.value })}
        />
      </Labeled>
      <Labeled label="Beschreibung (optional)">
        <input
          className="adm-input"
          maxLength={300}
          value={draft.description}
          onChange={(e) => setDraft({ ...draft, description: e.target.value })}
        />
      </Labeled>
      <div>
        <h3 className="text-sm font-medium">Code</h3>
        <p className="mb-1 text-sm text-[var(--adm-muted)]">
          Die Angaben von main(…) sind die Übergabewerte, return ist das Ergebnis. Das Skript hat kein Internet, keinen
          Zugriff auf Geräte oder Dateien und höchstens 15 Sekunden.
        </p>
        <CodeInput label="Code" value={draft.code} onChange={(code) => setDraft({ ...draft, code })} />
        {problem && (
          <p role="alert" className="mt-1 text-sm text-[var(--adm-bad)]">
            {problem}
          </p>
        )}
      </div>
      <section aria-label="Ausprobieren" className="adm-step grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-medium">Ausprobieren</h3>
          <Button icon={mdiPlay} disabled={running || !!problem} onClick={() => void run()}>
            {running ? "Läuft …" : "Skript starten"}
          </Button>
        </div>
        {params.map((p) => (
          <Labeled key={p.name} label={`${p.name} (${KIND[p.kind]})`}>
            <input
              className="adm-input"
              placeholder={p.required ? "" : `Vorgabe: ${p.default || "leer"}`}
              value={args[p.name] ?? ""}
              onChange={(e) => setArgs({ ...args, [p.name]: e.target.value })}
            />
          </Labeled>
        ))}
        {trial && (
          <div role="status" className="[overflow-wrap:anywhere]">
            {trial.ok ? (
              <>
                <p className="text-sm text-[var(--adm-muted)]">Ergebnis nach {trial.duration_ms} ms</p>
                <p className="whitespace-pre-wrap">{trial.text || "(leer)"}</p>
                {Object.entries(trial.fields).map(([k, v]) => (
                  <p key={k} className="text-sm">
                    {k}: {v}
                  </p>
                ))}
                {trial.printed && <pre className="mt-2 overflow-x-auto text-sm">{trial.printed}</pre>}
              </>
            ) : (
              <p className="text-[var(--adm-bad)]">{trial.text}</p>
            )}
          </div>
        )}
      </section>
    </EditorDialog>
  );
}

export default function Scripts() {
  const { connected, toast } = useAdmin();
  const { data, error, reload } = useLoad(api.scripts, [connected]);
  const [edit, setEdit] = useState<ScriptRow | "new" | null>(null);
  const [remove, setRemove] = useState<ScriptRow | null>(null);

  const drop = async (script: ScriptRow) => {
    setRemove(null);
    try {
      await api.deleteScript(script.id);
    } catch (e) {
      toast(message(e), "error");
    }
    void reload();
  };

  return (
    <>
      <PageTitle
        title="Python-Skripte"
        intro="Kleine Programme, die etwas ausrechnen oder auswählen und das Ergebnis zurückgeben. Benutzen kannst du sie in Quick-Responses und in Skills."
      >
        <Button tone="primary" icon={mdiPlus} onClick={() => setEdit("new")}>
          Neues Skript
        </Button>
      </PageTitle>
      <div className="grid gap-4">
        {error && <Notice>{error}</Notice>}
        {!data && !error && <Loading />}
        {data && !data.sandbox && (
          <Notice tone="info">
            Die abgeschottete Umgebung für Python läuft gerade nicht. Skripte lassen sich bearbeiten, aber nicht
            ausführen.
          </Notice>
        )}
        {data?.scripts.length === 0 && (
          <Card>
            <Empty>Noch keine Skripte. Schreib selbst eins, oder lass es dir unter Quick-Response von Claude bauen.</Empty>
          </Card>
        )}
        {data?.scripts.map((s) => (
          <Card
            key={s.id}
            title={s.name}
            action={
              <div className="flex items-center gap-2">
                <Button icon={mdiPencil} label={`${s.name} bearbeiten`} onClick={() => setEdit(s)} />
                <Button icon={mdiDelete} label={`${s.name} löschen`} onClick={() => setRemove(s)} />
              </div>
            }
          >
            <div className="grid gap-1 [overflow-wrap:anywhere]">
              {s.description && <p>{s.description}</p>}
              <p className="text-sm">
                {s.params.length ? `Übergabewerte: ${s.params.map(describe).join(", ")}` : "Keine Übergabewerte"}
              </p>
              <p className="text-sm text-[var(--adm-muted)]">
                {s.origin === "claude" ? "Mit Claude gebaut. " : ""}
                {s.used_by.length ? `Benutzt von ${s.used_by.map((u) => `„${u}“`).join(", ")}` : "Noch nicht benutzt"}
              </p>
            </div>
          </Card>
        ))}
      </div>
      {edit && <ScriptEditor script={edit === "new" ? null : edit} onClose={() => setEdit(null)} onSaved={() => void reload()} />}
      {remove && (
        <Dialog
          title="Skript löschen"
          onClose={() => setRemove(null)}
          footer={
            <>
              <Button onClick={() => setRemove(null)}>Behalten</Button>
              <Button tone="danger" onClick={() => void drop(remove)}>
                Löschen
              </Button>
            </>
          }
        >
          <p>„{remove.name}“ wird endgültig gelöscht.</p>
        </Dialog>
      )}
    </>
  );
}
