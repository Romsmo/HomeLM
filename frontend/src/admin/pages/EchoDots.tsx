import { mdiPencil, mdiPlus, mdiSpeaker, mdiTuneVariant, mdiVolumeHigh, mdiVolumeOff } from "@mdi/js";
import { useState } from "react";
import { type EspDevice, type EspEdit, type EspEntity, espApi } from "../api";
import { message, useAdmin } from "../data";
import { ago, showNumber } from "../format";
import { Button, Card, Dialog, Empty, Icon, Labeled, Loading, Notice, RoomInput, Row, Switch } from "../ui";
import { useLoad } from "../useLoad";

/** Kennung aus dem Namen ("Küche links" -> "kueche-links"), ohne vorhandene zu treffen. */
export function idFrom(name: string, taken: string[]): string {
  const plain = name
    .toLowerCase()
    .replace(/ä/g, "ae")
    .replace(/ö/g, "oe")
    .replace(/ü/g, "ue")
    .replace(/ß/g, "ss")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 36);
  const base = plain || "echo-dot";
  let id = base;
  for (let n = 2; taken.includes(id); n++) id = `${base}-${n}`;
  return id;
}

export function Announce({
  name,
  send,
  onClose,
}: {
  name: string;
  send: (text: string) => Promise<unknown>;
  onClose: () => void;
}) {
  const { toast } = useAdmin();
  const [text, setText] = useState("Hallo, hier spricht Cat.");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      await send(text.trim());
      toast("Durchsage gesprochen.");
      onClose();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };
  return (
    <Dialog
      title={`Durchsage: ${name}`}
      onClose={onClose}
      onSubmit={() => void run()}
      footer={
        <>
          <Button onClick={onClose}>Abbrechen</Button>
          <Button type="submit" tone="primary" disabled={busy || !text.trim()}>
            {busy ? "Spricht …" : "Sprechen"}
          </Button>
        </>
      }
    >
      {error && <Notice>{error}</Notice>}
      <Labeled label="Text">
        <textarea
          className="adm-input"
          rows={3}
          maxLength={300}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </Labeled>
    </Dialog>
  );
}

function EditDialog({
  device,
  taken,
  onClose,
  onSaved,
}: {
  device: EspDevice | null;
  taken: string[];
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { rooms, toast } = useAdmin();
  const [form, setForm] = useState({
    name: device?.name ?? "",
    room: device?.room ?? "",
    host: device?.host ?? "",
    port: String(device?.port ?? 6053),
    key: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sure, setSure] = useState(false);
  const set = (part: Partial<typeof form>) => setForm((f) => ({ ...f, ...part }));
  const input = (key: "name" | "host" | "port") => (
    <input className="adm-input" required value={form[key]} onChange={(e) => set({ [key]: e.target.value })} />
  );

  const run = async (act: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await act();
      await onSaved();
      toast(done);
      onClose();
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };
  const save = () => {
    const port = Number(form.port);
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      setError("Der Port muss eine Zahl zwischen 1 und 65535 sein.");
      return;
    }
    const body: EspEdit = { name: form.name.trim(), room: form.room.trim(), host: form.host.trim(), port };
    if (form.key.trim()) body.key = form.key.trim();
    void run(
      () => (device ? espApi.save(device.id, body) : espApi.create({ ...body, id: idFrom(body.name, taken) })),
      device ? "Echo Dot gespeichert." : "Echo Dot hinzugefügt.",
    );
  };

  return (
    <Dialog
      title={device ? device.name : "Echo Dot hinzufügen"}
      onClose={onClose}
      onSubmit={save}
      footer={
        <>
          <Button onClick={onClose}>Abbrechen</Button>
          <Button
            type="submit"
            tone="primary"
            disabled={busy || !form.name.trim() || !form.room.trim() || !form.host.trim() || !(device || form.key.trim())}
          >
            {device ? "Speichern" : "Hinzufügen"}
          </Button>
        </>
      }
    >
      {error && <Notice>{error}</Notice>}
      <Labeled label="Name">{input("name")}</Labeled>
      <Labeled label="Raum" hint="„Licht an“ schaltet das Licht in diesem Raum.">
        <RoomInput value={form.room} onChange={(room) => set({ room })} rooms={rooms} />
      </Labeled>
      <div className="grid grid-cols-[minmax(0,1fr)_7rem] gap-3">
        <Labeled label="IP-Adresse">{input("host")}</Labeled>
        <Labeled label="Port">{input("port")}</Labeled>
      </div>
      <Labeled
        label="Geräteschlüssel"
        hint={device?.has_key ? "Ist gespeichert. Leer lassen, um ihn zu behalten." : "Den Schlüssel legt techo5 beim Einrichten fest."}
      >
        <input
          type="password"
          autoComplete="off"
          className="adm-input"
          value={form.key}
          onChange={(e) => set({ key: e.target.value })}
        />
      </Labeled>
      {device && (
        <div className="grid gap-2 border-t border-[var(--adm-line)] pt-4">
          <div>
            <Button tone="danger" disabled={busy} onClick={() => setSure(true)}>
              Entfernen
            </Button>
          </div>
          {sure && (
            <Notice>
              <div className="grid gap-2">
                <span>Cat trennt die Verbindung und vergisst den Schlüssel. Am Gerät ändert sich nichts.</span>
                <div>
                  <Button
                    tone="danger"
                    disabled={busy}
                    onClick={() => void run(() => espApi.remove(device.id), "Echo Dot entfernt.")}
                  >
                    Echo Dot entfernen
                  </Button>
                </div>
              </div>
            </Notice>
          )}
        </div>
      )}
    </Dialog>
  );
}

function RangeControl({
  label,
  value,
  min,
  max,
  step,
  unit,
  onCommit,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  unit?: string | null;
  onCommit: (v: number) => void;
}) {
  const [draft, setDraft] = useState<number | null>(null);
  const commit = () => {
    if (draft !== null && draft !== value) onCommit(draft);
    setDraft(null);
  };
  return (
    <span className="flex items-center gap-3">
      <input
        type="range"
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={draft ?? value}
        onChange={(e) => setDraft(Number(e.target.value))}
        onPointerUp={commit}
        onKeyUp={commit}
        onBlur={commit}
        className="h-9 w-32 accent-cyan-400"
      />
      <span className="w-16 text-right text-sm tabular-nums">
        {showNumber(draft ?? value)}
        {unit ? ` ${unit}` : ""}
      </span>
    </span>
  );
}

/** Neue Firmware erst nach einer zweiten Bestätigung: Das Gerät fällt dabei eine Weile aus. */
function Update({ entity: e, onSet }: { entity: EspEntity; onSet: (value: unknown) => void }) {
  const [sure, setSure] = useState(false);
  const fresh = !!e.latest_version && e.latest_version !== e.current_version;
  const act = () => {
    if (fresh && !sure) return setSure(true);
    setSure(false);
    onSet(fresh ? "install" : "check");
  };
  const text = !fresh ? "Suchen" : sure ? "Wirklich installieren" : "Installieren";
  return (
    <span className="flex flex-wrap items-center justify-end gap-2 text-sm">
      {fresh ? `${e.current_version ?? "?"}, neu: ${e.latest_version}` : (e.current_version ?? "unbekannt")}
      <Button label={`${e.name}: ${text}`} onClick={act}>
        {text}
      </Button>
    </span>
  );
}

export function EntityControl({ entity: e, onSet }: { entity: EspEntity; onSet: (value: unknown) => void }) {
  switch (e.type) {
    case "switch":
      return <Switch on={e.state === true} label={e.name} onChange={onSet} />;
    case "number":
      return (
        <RangeControl
          label={e.name}
          value={Number(e.state ?? e.min ?? 0)}
          min={e.min ?? 0}
          max={e.max ?? 100}
          step={e.step || 1}
          unit={e.unit}
          onCommit={onSet}
        />
      );
    case "select":
      return (
        <select
          aria-label={e.name}
          className="adm-select"
          value={String(e.state ?? "")}
          onChange={(ev) => onSet(ev.target.value)}
        >
          {e.state === null && <option value="">Unbekannt</option>}
          {(e.options ?? []).map((o) => (
            <option key={o}>{o}</option>
          ))}
        </select>
      );
    case "button":
      return (
        <Button label={`${e.name} auslösen`} onClick={() => onSet(null)}>
          Auslösen
        </Button>
      );
    case "media_player":
      return (
        <span className="flex items-center gap-2">
          <Button
            icon={e.muted ? mdiVolumeOff : mdiVolumeHigh}
            label={e.muted ? "Ton einschalten" : "Stummschalten"}
            onClick={() => onSet({ muted: !e.muted })}
          />
          <RangeControl
            label={`${e.name} Lautstärke`}
            value={Math.round((e.volume ?? 0) * 100)}
            min={0}
            max={100}
            step={5}
            unit="%"
            onCommit={(v) => onSet({ volume: v / 100 })}
          />
        </span>
      );
    case "update": {
      if (e.state === "installing") {
        const done = typeof e.progress === "number" ? ` ${Math.round(e.progress)} %` : "";
        return <span className="text-sm tabular-nums">Wird installiert{done}</span>;
      }
      return <Update entity={e} onSet={onSet} />;
    }
    default: {
      const text =
        e.state === null
          ? "unbekannt"
          : typeof e.state === "boolean"
            ? e.state
              ? "Ja"
              : "Nein"
            : typeof e.state === "number"
              ? showNumber(e.state)
              : e.state;
      return (
        <span className="text-sm tabular-nums">
          {text}
          {e.unit && e.state !== null ? ` ${e.unit}` : ""}
        </span>
      );
    }
  }
}

/** Mindestens eines bleibt aktiv. Ist das Gerät voll, ersetzt das neue Wort das älteste. */
export function nextWakeWords(device: EspDevice, id: string, on: boolean): string[] {
  if (!on) return device.active_wake_words.filter((w) => w !== id);
  return [...device.active_wake_words, id].slice(-Math.max(device.max_wake_words, 1));
}

function DetailDialog({
  device,
  onClose,
  onChanged,
}: {
  device: EspDevice;
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const { data, error, reload } = useLoad(() => espApi.entities(device.id), [device.id]);
  const [failure, setFailure] = useState<string | null>(null);

  const run = async (act: () => Promise<unknown>, after: () => Promise<void>) => {
    try {
      await act();
      setFailure(null);
    } catch (e) {
      setFailure(message(e));
    }
    await after();
  };
  const toggleWord = (id: string, on: boolean) => {
    const active = nextWakeWords(device, id, on);
    return run(() => espApi.wakeWords(device.id, active), onChanged);
  };
  const last = device.active_wake_words.length === 1;

  return (
    <Dialog title={`${device.name} einstellen`} onClose={onClose}>
      {(failure ?? error) && <Notice>{failure ?? error}</Notice>}
      {device.wake_words.length > 0 && (
        <section aria-label="Aktivierungswörter">
          <h3 className="font-medium">Aktivierungswörter</h3>
          {device.max_wake_words > 1 && (
            <p className="text-sm text-[var(--adm-muted)]">Höchstens {device.max_wake_words} gleichzeitig.</p>
          )}
          <ul className="-mx-4">
            {device.wake_words.map((w) => {
              const on = device.active_wake_words.includes(w.id);
              return (
                <Row key={w.id} title={w.phrase}>
                  <Switch on={on} label={w.phrase} disabled={on && last} onChange={(v) => void toggleWord(w.id, v)} />
                </Row>
              );
            })}
          </ul>
        </section>
      )}
      <section aria-label="Gerät">
        <h3 className="font-medium">Gerät</h3>
        {!data && !error && <Loading />}
        {data?.entities.length === 0 && <Empty>Das Gerät meldet keine Einstellungen.</Empty>}
        <ul className="-mx-4">
          {data?.entities.map((e) => (
            <Row key={`${e.type}-${e.key}`} title={e.name}>
              <EntityControl entity={e} onSet={(v) => void run(() => espApi.setEntity(device.id, e.key, v), reload)} />
            </Row>
          ))}
        </ul>
      </section>
      {(device.model || device.firmware) && (
        <p className="text-sm text-[var(--adm-muted)]">
          {[device.model, device.firmware && `Firmware ${device.firmware}`].filter(Boolean).join(", ")}
        </p>
      )}
    </Dialog>
  );
}

/** Echo Dots mit techo5. Unsichtbar, solange das Backend sie nicht kennt. */
export function EchoDots() {
  const { connected } = useAdmin();
  const { data, error, reload } = useLoad(espApi.list, [connected]);
  const [open, setOpen] = useState<{ what: "edit" | "detail" | "say"; id: string | null } | null>(null);
  if (error) return <Notice>{error}</Notice>;
  if (!data) return null;
  const device = data.devices.find((d) => d.id === open?.id) ?? null;
  const close = () => setOpen(null);
  return (
    <>
      {data.error && <Notice>{data.error}</Notice>}
      <Card
        title="Echo Dots"
        flush
        action={
          <Button icon={mdiPlus} onClick={() => setOpen({ what: "edit", id: null })}>
            Hinzufügen
          </Button>
        }
      >
        {data.devices.length === 0 ? (
          <Empty>Noch kein Echo Dot. Er muss zuerst mit techo5 umgerüstet sein.</Empty>
        ) : (
          <ul>
            {data.devices.map((d) => (
              <Row
                key={d.id}
                icon={
                  <span
                    className="adm-badge"
                    style={{ "--tone": d.connected ? "var(--adm-ok)" : undefined } as React.CSSProperties}
                  >
                    <Icon path={mdiSpeaker} />
                  </span>
                }
                title={<span className="font-medium">{d.name}</span>}
                sub={
                  d.connected
                    ? `${d.room}, verbunden${d.since ? ` ${ago(d.since)}` : ""}`
                    : `${d.room}, ${d.error ?? "nicht verbunden"}`
                }
              >
                {d.connected && (
                  <>
                    <Button onClick={() => setOpen({ what: "say", id: d.id })}>Durchsage</Button>
                    <Button
                      icon={mdiTuneVariant}
                      label={`${d.name} einstellen`}
                      onClick={() => setOpen({ what: "detail", id: d.id })}
                    />
                  </>
                )}
                <Button
                  icon={mdiPencil}
                  label={`${d.name} bearbeiten`}
                  onClick={() => setOpen({ what: "edit", id: d.id })}
                />
              </Row>
            ))}
          </ul>
        )}
      </Card>
      {open?.what === "edit" && (
        <EditDialog device={device} taken={data.devices.map((d) => d.id)} onClose={close} onSaved={reload} />
      )}
      {open?.what === "detail" && device && <DetailDialog device={device} onClose={close} onChanged={reload} />}
      {open?.what === "say" && device && (
        <Announce name={device.name} send={(t) => espApi.announce(device.id, t)} onClose={close} />
      )}
    </>
  );
}
