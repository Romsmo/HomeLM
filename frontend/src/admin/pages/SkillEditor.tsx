import { mdiDelete, mdiPlus } from "@mdi/js";
import { useState } from "react";
import { type Op, type SkillEdit, type SkillRow, type Trigger, api } from "../api";
import { message } from "../data";
import StepsEditor, { DeviceSelect, OPS, type Sources, slotsIn, useSources } from "../StepsEditor";
import { Button, EditorDialog, Labeled, Lines, linesOf } from "../ui";

const DAYS = ["mo", "di", "mi", "do", "fr", "sa", "so"];

function TriggerFields({ trigger, set, sources }: { trigger: Trigger; set: (t: Trigger) => void; sources: Sources }) {
  if (trigger.kind === "time") {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="time"
          aria-label="Uhrzeit"
          className="adm-input !w-auto"
          required
          value={trigger.at}
          onChange={(e) => set({ ...trigger, at: e.target.value })}
        />
        {DAYS.map((d) => (
          <label key={d} className="adm-chip">
            <input
              type="checkbox"
              checked={trigger.days.includes(d)}
              onChange={(e) =>
                set({ ...trigger, days: DAYS.filter((x) => (x === d ? e.target.checked : trigger.days.includes(x))) })
              }
            />
            {d[0]?.toUpperCase()}
            {d[1]}
          </label>
        ))}
        <span className="text-sm text-[var(--adm-muted)]">Ohne Auswahl täglich</span>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <DeviceSelect value={trigger.device} devices={sources.devices} onChange={(device) => set({ ...trigger, device })} />
      <select
        aria-label="Vergleich"
        className="adm-select"
        value={trigger.op}
        onChange={(e) => set({ ...trigger, op: e.target.value as Op })}
      >
        {OPS.map(([op, label]) => (
          <option key={op} value={op}>
            {label}
          </option>
        ))}
      </select>
      <input
        aria-label="Zustand"
        className="adm-input !w-28"
        required
        maxLength={40}
        placeholder="an, zu, 25"
        value={trigger.value}
        onChange={(e) => set({ ...trigger, value: e.target.value })}
      />
    </div>
  );
}

export default function SkillEditor({
  skill,
  onClose,
  onSaved,
}: {
  skill: SkillRow | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const sources = useSources();
  const [start] = useState<SkillEdit>(() => skill?.edit ?? { name: "", phrases: [], triggers: [], steps: [] });
  const [name, setName] = useState(start.name);
  const [phrases, setPhrases] = useState(start.phrases.join("\n"));
  const [triggers, setTriggers] = useState(start.triggers);
  const [steps, setSteps] = useState(start.steps);
  const [error, setError] = useState<string | null>(null);
  const body: SkillEdit = { name: name.trim(), phrases: linesOf(phrases), triggers, steps };

  const save = async () => {
    setError(null);
    if (steps.length === 0) return setError("Es fehlt noch, was passieren soll.");
    if (body.phrases.length === 0 && triggers.length === 0) {
      return setError("Es fehlt ein Satz oder ein Auslöser, mit dem der Skill startet.");
    }
    try {
      await (skill ? api.saveSkill(skill.id, body) : api.createSkill(body));
      onSaved();
      onClose();
    } catch (e) {
      setError(message(e));
    }
  };

  return (
    <EditorDialog
      title={skill ? `„${skill.name}“ bearbeiten` : "Neuer Skill"}
      dirty={JSON.stringify(body) !== JSON.stringify({ ...start, name: start.name.trim() })}
      error={error}
      onClose={onClose}
      onSave={save}
    >
      <Labeled label="Name">
        <input className="adm-input" required maxLength={60} value={name} onChange={(e) => setName(e.target.value)} />
      </Labeled>
      <Labeled label="Startet, wenn du sagst" hint="Ein Satz pro Zeile. {zahl} und {text} stehen für eine Angabe.">
        <Lines value={phrases} onChange={setPhrases} placeholder="Filmabend" />
      </Labeled>
      <section aria-label="Auslöser" className="grid gap-2">
        <h3 className="text-sm font-medium">Startet von selbst (optional)</h3>
        {triggers.map((t, i) => (
          <div key={i} className="adm-step flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <TriggerFields
                trigger={t}
                sources={sources}
                set={(next) => setTriggers(triggers.map((old, j) => (j === i ? next : old)))}
              />
            </div>
            <Button
              icon={mdiDelete}
              label={`Auslöser ${i + 1} löschen`}
              onClick={() => setTriggers(triggers.filter((_, j) => j !== i))}
            />
          </div>
        ))}
        <div className="flex flex-wrap gap-2">
          <Button icon={mdiPlus} onClick={() => setTriggers([...triggers, { kind: "time", at: "07:00", days: [] }])}>
            Uhrzeit
          </Button>
          <Button
            icon={mdiPlus}
            onClick={() => setTriggers([...triggers, { kind: "device", device: "", op: "==", value: "an" }])}
          >
            Gerätezustand
          </Button>
        </div>
      </section>
      <section aria-label="Ablauf">
        <h3 className="mb-2 text-sm font-medium">Ablauf</h3>
        <StepsEditor
          steps={steps}
          onChange={setSteps}
          sources={sources}
          slots={slotsIn(phrases).filter((s) => s === "zahl" || s === "text")}
        />
      </section>
    </EditorDialog>
  );
}
