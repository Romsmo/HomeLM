import { mdiPencil } from "@mdi/js";
import { useState } from "react";
import { type QuickBuiltin, api } from "../api";
import { message, useAdmin } from "../data";
import { Button, Card, EditorDialog, Labeled, Lines, Row, Switch, Toggle, linesOf } from "../ui";
import { Variants } from "./QuickResponses";

type Reply = QuickBuiltin["replies"][number];

function ReplyEditor({
  reply,
  onClose,
  onSave,
}: {
  reply: Reply;
  onClose: () => void;
  onSave: (texts: string[]) => Promise<void>;
}) {
  const [text, setText] = useState(reply.texts.join("\n"));
  const [error, setError] = useState<string | null>(null);
  const valued = reply.kind === "prozent" || reply.kind === "grad";
  return (
    <EditorDialog
      title={`Antworten: ${reply.label}`}
      dirty={linesOf(text).join("\n") !== reply.texts.join("\n")}
      error={error}
      onClose={onClose}
      onSave={async () => {
        setError(null);
        try {
          await onSave(linesOf(text));
          onClose();
        } catch (e) {
          setError(message(e));
        }
      }}
    >
      <Labeled
        label="Antworten"
        hint={`Eine pro Zeile, Cat wechselt ab. {geraet} ist der Name${valued ? ", {wert} die Zahl" : ""}. Leer lassen stellt die Vorgabe wieder her.`}
      >
        <Lines rows={7} value={text} onChange={setText} />
      </Labeled>
    </EditorDialog>
  );
}

export default function QuickBuiltinTab({
  builtin,
  onSaved,
  reload,
}: {
  builtin: QuickBuiltin;
  onSaved: (builtin: QuickBuiltin) => void;
  reload: () => void;
}) {
  const { toast } = useAdmin();
  const [edit, setEdit] = useState<Reply | null>(null);
  const [busy, setBusy] = useState(false);
  const off = builtin.areas.filter((a) => !a.on).map((a) => a.key);

  const save = async (change: { off?: string[]; creative?: boolean; replies?: Record<string, string[]> }) =>
    onSaved(await api.saveBuiltin({ off, creative: builtin.creative, replies: {}, ...change }));

  const quick = async (change: Parameters<typeof save>[0]) => {
    setBusy(true);
    try {
      await save(change);
    } catch (e) {
      toast(message(e), "error");
    }
    setBusy(false);
  };

  return (
    <>
      <Card title="Was Cat ohne KI beantwortet" flush>
        <ul>
          {builtin.areas.map((a) => (
            <Row key={a.key} title={a.label} sub={a.examples.map((e) => `„${e}“`).join(", ")}>
              {a.fixed ? (
                <span className="text-sm text-[var(--adm-muted)]">immer an</span>
              ) : (
                <Switch
                  on={a.on}
                  label={a.label}
                  disabled={busy}
                  onChange={(on) => void quick({ off: on ? off.filter((k) => k !== a.key) : [...off, a.key] })}
                />
              )}
            </Row>
          ))}
        </ul>
      </Card>
      <Card title="Antworten beim Schalten">
        <Toggle
          label="KI schreibt weitere Antworten dazu"
          hint="Nur im Leerlauf und nur, wenn die Aussage gleich bleibt. Geschaltet wird immer sofort."
          on={builtin.creative}
          disabled={busy}
          onChange={(creative) => void quick({ creative })}
        />
      </Card>
      <Card flush>
        <ul>
          {builtin.replies.map((r) => (
            <Row
              key={r.kind}
              title={r.label}
              sub={
                <>
                  {r.texts.join(" · ")}
                  {r.changed && " (von dir geändert)"}
                  <Variants where={r.kind} texts={r.variants} reload={reload} />
                </>
              }
            >
              <Button icon={mdiPencil} label={`Antworten für „${r.label}“ bearbeiten`} onClick={() => setEdit(r)} />
            </Row>
          ))}
        </ul>
      </Card>
      {edit && (
        <ReplyEditor
          reply={edit}
          onClose={() => setEdit(null)}
          onSave={(texts) => save({ replies: { [edit.kind]: texts } })}
        />
      )}
    </>
  );
}
