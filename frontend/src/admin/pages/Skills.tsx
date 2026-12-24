import { mdiDelete, mdiPencil, mdiPlay, mdiPlus, mdiStop } from "@mdi/js";
import { useState } from "react";
import { type SkillRow, api } from "../api";
import { message, useAdmin } from "../data";
import { ago, count } from "../format";
import { Button, Card, Dialog, Empty, Loading, Notice, PageTitle, Switch } from "../ui";
import { useLoad } from "../useLoad";
import SkillEditor from "./SkillEditor";

function history(s: SkillRow): string {
  const by = s.origin === "claude" ? "Mit Claude gebaut" : "Von Cat gebaut";
  return s.last_run === null
    ? `${by}, noch nie gelaufen`
    : `${by}, ${count(s.runs, "Mal", "Mal")} gelaufen, zuletzt ${ago(s.last_run)}`;
}

export default function Skills() {
  const { connected, toast } = useAdmin();
  const { data, error, reload } = useLoad(api.skills, [connected]);
  const [busy, setBusy] = useState<string | null>(null);
  const [remove, setRemove] = useState<SkillRow | null>(null);
  const [edit, setEdit] = useState<SkillRow | "new" | null>(null);

  const act = async (skill: SkillRow, action: () => Promise<{ message?: string } | unknown>) => {
    setBusy(skill.id);
    try {
      const result = (await action()) as { message?: string };
      if (result.message) toast(result.message);
    } catch (e) {
      toast(message(e), "error");
    }
    setBusy(null);
    void reload();
  };

  return (
    <>
      <PageTitle
        title="Skills"
        intro="Abläufe, die Cat auf einen Satz, zu einer Uhrzeit oder bei einem Gerätezustand ausführt. Neue beschreibst du Cat im Gespräch, zum Beispiel mit „Wenn ich Filmabend sage, mach das Licht aus und die Rollos runter“, oder du baust sie hier."
      >
        <Button tone="primary" icon={mdiPlus} onClick={() => setEdit("new")}>
          Neuer Skill
        </Button>
      </PageTitle>
      <div className="grid gap-4">
        {error && <Notice>{error}</Notice>}
        {!data && !error && <Loading />}
        {data?.length === 0 && (
          <Card>
            <Empty>Noch keine Skills. Beschreibe Cat einfach, was passieren soll und mit welchem Satz es startet.</Empty>
          </Card>
        )}
        {data?.map((s) => (
          <Card
            key={s.id}
            title={s.name}
            action={
              <div className="flex items-center gap-2">
                {s.status !== "wish" && (
                  <Switch
                    on={s.status === "active"}
                    label={`${s.name} aktiv`}
                    disabled={busy !== null}
                    onChange={(on) => void act(s, () => api.enableSkill(s.id, on))}
                  />
                )}
                <Button icon={mdiPencil} label={`${s.name} bearbeiten`} onClick={() => setEdit(s)} />
                <Button icon={mdiDelete} label={`${s.name} löschen`} onClick={() => setRemove(s)} />
              </div>
            }
          >
            {s.status === "wish" ? (
              <p className="[overflow-wrap:anywhere]">
                Noch nicht gebaut. Dein Wunsch: „{s.wish}“ Sag „Bau den Skill {s.name} fertig“.
              </p>
            ) : (
              <>
                <p className="[overflow-wrap:anywhere]">Startet {s.starts}.</p>
                <ol className="mt-2 list-decimal pl-5 [overflow-wrap:anywhere]">
                  {s.steps.map((step, i) => (
                    <li key={i}>{step}</li>
                  ))}
                </ol>
                {s.code.length > 0 && (
                  <details className="mt-3">
                    <summary className="cursor-pointer text-sm">Programm ansehen</summary>
                    <pre className="mt-2 overflow-x-auto text-sm">{s.code.join("\n\n")}</pre>
                  </details>
                )}
                {s.last_error && (
                  <div className="mt-3">
                    <Notice>{s.last_error}</Notice>
                  </div>
                )}
                <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                  <span className="text-sm text-[var(--adm-muted)]">{history(s)}</span>
                  {s.running ? (
                    <Button
                      icon={mdiStop}
                      label={`${s.name} stoppen`}
                      onClick={() => void act(s, () => api.stopSkill(s.id))}
                    >
                      Stoppen
                    </Button>
                  ) : (
                    !s.needs_value && (
                      <Button
                        icon={mdiPlay}
                        label={`${s.name} starten`}
                        disabled={s.status !== "active" || busy !== null}
                        onClick={() => void act(s, () => api.runSkill(s.id))}
                      >
                        {busy === s.id ? "Läuft …" : "Starten"}
                      </Button>
                    )
                  )}
                </div>
              </>
            )}
          </Card>
        ))}
      </div>
      {edit && (
        <SkillEditor skill={edit === "new" ? null : edit} onClose={() => setEdit(null)} onSaved={() => void reload()} />
      )}
      {remove && (
        <Dialog
          title="Skill löschen"
          onClose={() => setRemove(null)}
          footer={
            <>
              <Button onClick={() => setRemove(null)}>Behalten</Button>
              <Button
                tone="danger"
                onClick={() => {
                  setRemove(null);
                  void act(remove, () => api.deleteSkill(remove.id));
                }}
              >
                Löschen
              </Button>
            </>
          }
        >
          <p>„{remove.name}“ wird gelöscht. Du kannst ihn Cat jederzeit neu beschreiben.</p>
        </Dialog>
      )}
    </>
  );
}
