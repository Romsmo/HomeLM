import { useState } from "react";
import { displayState } from "../../components/devices/deviceUtils";
import { type AdminDevice, type DeviceOverride, api } from "../api";
import { message, useAdmin } from "../data";
import { TYPE_LABEL } from "../deviceLook";
import { Button, Dialog, Labeled, Notice, RoomInput, Toggle } from "../ui";

export function splitWords(text: string): string[] {
  return text
    .split(",")
    .map((w) => w.trim())
    .filter(Boolean);
}

export interface Draft {
  name: string;
  room: string;
  synonyms: string;
  asLight: boolean;
  listed: boolean;
  locked: boolean;
  confirm: boolean;
}

export function draftOf(d: AdminDevice): Draft {
  return {
    name: d.name,
    room: d.room,
    synonyms: (d.override.synonyms ?? []).join(", "),
    asLight: d.type === "light",
    listed: d.listed,
    locked: !!d.override.locked,
    confirm: d.risk === "high",
  };
}

/** Nur was vom Original abweicht, wird gespeichert. So kommen spätere Änderungen in openHAB an. */
export function overrideFrom(d: AdminDevice, draft: Draft): DeviceOverride {
  const out: DeviceOverride = {};
  const name = draft.name.trim();
  if (name !== d.base.name) out.name = name;
  const room = draft.room.trim();
  if (room !== d.room) out.room = room;
  else if (d.override.room) out.room = d.override.room;
  const synonyms = splitWords(draft.synonyms);
  if (synonyms.length) out.synonyms = synonyms;
  if (d.base.type === "light" || d.base.type === "switch") {
    const type = draft.asLight ? "light" : "switch";
    if (type !== d.base.type) out.type = type;
  }
  if (draft.listed !== d.base.listed) out.listed = draft.listed;
  if (draft.locked) out.locked = true;
  if (draft.confirm && d.base.risk !== "high") out.risk = "high";
  return out;
}

export default function DeviceDialog({ device, onClose }: { device: AdminDevice; onClose: () => void }) {
  const { rooms, reloadDevices, toast } = useAdmin();
  const [draft, setDraft] = useState(() => draftOf(device));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (part: Partial<Draft>) => setDraft((d) => ({ ...d, ...part }));
  const changed = Object.keys(device.override).length > 0;

  const save = async (body: DeviceOverride, done: string) => {
    setBusy(true);
    try {
      await api.saveDevice(device.id, body);
      await reloadDevices();
      toast(done);
      onClose();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={device.name}
      onClose={onClose}
      onSubmit={() => void save(overrideFrom(device, draft), "Gerät gespeichert.")}
      footer={
        <>
          {changed && (
            <Button disabled={busy} onClick={() => void save({}, "Original wiederhergestellt.")}>
              Auf Original zurücksetzen
            </Button>
          )}
          <Button onClick={onClose}>Abbrechen</Button>
          <Button tone="primary" type="submit" disabled={busy || !draft.name.trim() || !draft.room.trim()}>
            Speichern
          </Button>
        </>
      }
    >
      {error && <Notice>{error}</Notice>}
      <Labeled
        label="Name"
        hint={device.base.name !== device.name ? `Im Original: ${device.base.name}. Cat versteht beide Namen.` : undefined}
      >
        <input
          className="adm-input"
          required
          maxLength={100}
          value={draft.name}
          onChange={(e) => set({ name: e.target.value })}
        />
      </Labeled>
      <Labeled label="Raum" hint="Ein neuer Name legt einen neuen Raum an.">
        <RoomInput value={draft.room} onChange={(room) => set({ room })} rooms={rooms} />
      </Labeled>
      <Labeled label="Weitere Namen" hint="Mit Komma getrennt. Auch auf diese Namen hört das Gerät.">
        <input className="adm-input" value={draft.synonyms} onChange={(e) => set({ synonyms: e.target.value })} />
      </Labeled>
      <Toggle
        label="In Listen und Übersicht zeigen"
        hint="Ausgeblendete Geräte findet Cat weiterhin, wenn du nach ihnen fragst."
        on={draft.listed}
        onChange={(listed) => set({ listed })}
      />
      {device.can_control && (
        <>
          {(device.base.type === "light" || device.base.type === "switch") && (
            <Toggle
              label="Als Licht behandeln"
              hint="Dann gehört es dazu, wenn du nach dem Licht fragst."
              on={draft.asLight}
              onChange={(asLight) => set({ asLight })}
            />
          )}
          <Toggle
            label="Immer nachfragen"
            hint={
              device.base.risk === "high"
                ? "Türen, Schlösser und Garagen brauchen immer eine Bestätigung."
                : "Cat schaltet erst, wenn du im Browser bestätigst."
            }
            on={draft.confirm}
            disabled={device.base.risk === "high"}
            onChange={(confirm) => set({ confirm })}
          />
          <Toggle
            label="Sperren"
            hint="Cat liest den Zustand, schaltet das Gerät aber nie."
            on={draft.locked}
            onChange={(locked) => set({ locked })}
          />
        </>
      )}
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 border-t border-[var(--adm-line)] pt-4 text-sm text-[var(--adm-muted)]">
        <dt>Zustand</dt>
        <dd>{displayState(device)}</dd>
        <dt>Typ</dt>
        <dd>{TYPE_LABEL[device.type]}</dd>
        <dt>Item</dt>
        <dd className="font-mono [overflow-wrap:anywhere]">{device.item}</dd>
        <dt>Herkunft</dt>
        <dd>{device.source === "manual" ? "Von Hand in devices.yaml" : "Automatisch aus openHAB erkannt"}</dd>
      </dl>
    </Dialog>
  );
}
