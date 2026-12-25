import { mdiPencil, mdiRefresh } from "@mdi/js";
import { useMemo, useState } from "react";
import { displayState } from "../../components/devices/deviceUtils";
import DeviceControls from "../DeviceControls";
import { type AdminDevice, type DeviceOverride, api } from "../api";
import { message, useAdmin } from "../data";
import { TYPE_LABEL, deviceIcon, deviceTone } from "../deviceLook";
import { count } from "../format";
import { Button, Dialog, Empty, Icon, Labeled, Loading, Notice, PageTitle, RoomInput, Search } from "../ui";
import DeviceDialog from "./DeviceDialog";

type Status = "" | "steuerbar" | "offline" | "gesperrt" | "angepasst" | "ausgeblendet";
const STATUS: { value: Status; label: string }[] = [
  { value: "", label: "Jeder Status" },
  { value: "steuerbar", label: "Steuerbar" },
  { value: "offline", label: "Nicht erreichbar" },
  { value: "gesperrt", label: "Gesperrt" },
  { value: "angepasst", label: "Angepasst" },
  { value: "ausgeblendet", label: "Ausgeblendet" },
];

export interface Filter {
  text: string;
  room: string;
  type: string;
  status: Status;
}

export function filterDevices(devices: AdminDevice[], f: Filter): AdminDevice[] {
  const words = f.text.toLowerCase().split(/\s+/).filter(Boolean);
  return devices
    .filter((d) => {
      // Ausgeblendete (technische) Geräte nur, wenn man danach sucht oder filtert.
      if (f.status === "ausgeblendet" ? d.listed : !d.listed && !words.length && f.status !== "angepasst") return false;
      if (f.status === "steuerbar" && !d.controllable) return false;
      if (f.status === "offline" && d.online) return false;
      if (f.status === "gesperrt" && !d.locked) return false;
      if (f.status === "angepasst" && Object.keys(d.override).length === 0) return false;
      if (f.room && d.room !== f.room) return false;
      if (f.type === "licht" ? d.type !== "light" && d.type !== "dimmer" : f.type && d.type !== f.type) return false;
      const hay = `${d.name} ${d.room} ${d.item} ${(d.override.synonyms ?? []).join(" ")}`.toLowerCase();
      return words.every((w) => hay.includes(w));
    })
    .sort((a, b) => a.room.localeCompare(b.room, "de") || a.name.localeCompare(b.name, "de"));
}

function BulkBar({ chosen, onDone }: { chosen: AdminDevice[]; onDone: () => void }) {
  const { rooms, reloadDevices, toast } = useAdmin();
  const [busy, setBusy] = useState(false);
  const [room, setRoom] = useState<string | null>(null);

  const apply = async (part: (d: AdminDevice) => DeviceOverride) => {
    setBusy(true);
    let done = 0;
    let failed: string | null = null;
    for (const d of chosen) {
      try {
        await api.saveDevice(d.id, { ...d.override, ...part(d) });
        done += 1;
      } catch (e) {
        failed ??= `${d.name}: ${message(e)}`;
      }
    }
    await reloadDevices();
    setBusy(false);
    if (failed) toast(`${done} von ${chosen.length} gespeichert. ${failed}`, "error");
    else toast(`${count(done, "Gerät", "Geräte")} gespeichert.`);
    onDone();
  };
  const listed = (value: boolean) => (d: AdminDevice) => ({ listed: value === d.base.listed ? undefined : value });

  return (
    <div className="sticky top-0 z-10 mb-3 flex flex-wrap items-center gap-2 rounded-xl border border-[var(--adm-accent)] bg-[var(--adm-raise)] p-3">
      <span className="mr-auto text-sm">{count(chosen.length, "Gerät", "Geräte")} ausgewählt</span>
      <Button disabled={busy} onClick={() => setRoom("")}>
        Raum zuweisen
      </Button>
      <Button disabled={busy} onClick={() => void apply(listed(false))}>
        Ausblenden
      </Button>
      <Button disabled={busy} onClick={() => void apply(listed(true))}>
        Einblenden
      </Button>
      <Button disabled={busy} onClick={() => void apply(() => ({ locked: true }))}>
        Sperren
      </Button>
      <Button disabled={busy} onClick={() => void apply(() => ({ locked: undefined }))}>
        Entsperren
      </Button>
      <Button onClick={onDone}>Auswahl aufheben</Button>
      {room !== null && (
        <Dialog
          title="Raum zuweisen"
          onClose={() => setRoom(null)}
          onSubmit={() => void apply(() => ({ room: room.trim() }))}
          footer={
            <>
              <Button onClick={() => setRoom(null)}>Abbrechen</Button>
              <Button type="submit" tone="primary" disabled={busy || !room.trim()}>
                Zuweisen
              </Button>
            </>
          }
        >
          <Labeled label="Raum" hint={`Gilt für ${count(chosen.length, "Gerät", "Geräte")}. Ein neuer Name legt einen neuen Raum an.`}>
            <RoomInput value={room} onChange={setRoom} rooms={rooms} />
          </Labeled>
        </Dialog>
      )}
    </div>
  );
}

export default function Devices({ query }: { query: URLSearchParams }) {
  const { devices, devicesError, rooms, command, reloadDevices, toast } = useAdmin();
  const [filter, setFilter] = useState<Filter>(() => ({
    text: query.get("suche") ?? "",
    room: query.get("raum") ?? "",
    type: query.get("typ") ?? "",
    status: STATUS.find((s) => s.value === query.get("status"))?.value ?? "",
  }));
  const [editing, setEditing] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [refreshing, setRefreshing] = useState(false);
  const set = (part: Partial<Filter>) => setFilter((f) => ({ ...f, ...part }));

  const shown = useMemo(() => filterDevices(devices ?? [], filter), [devices, filter]);
  const chosen = shown.filter((d) => selected.has(d.id));
  const edited = devices?.find((d) => d.id === editing);
  const hidden = (devices ?? []).filter((d) => !d.listed).length;

  const toggle = (id: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  const refresh = async () => {
    setRefreshing(true);
    try {
      const { devices: n } = await api.refreshDevices();
      await reloadDevices();
      toast(`Geräteliste neu gelesen: ${count(n, "Gerät", "Geräte")}.`);
    } catch (e) {
      toast(message(e), "error");
    }
    setRefreshing(false);
  };

  return (
    <>
      <PageTitle
        title="Geräte"
        intro="Namen, Räume und Sperren gelten nur in Cat. An openHAB ändert sich dadurch nichts."
      >
        <Button icon={mdiRefresh} disabled={refreshing} onClick={() => void refresh()}>
          Neu aus openHAB lesen
        </Button>
      </PageTitle>
      {devicesError && <Notice>{devicesError}</Notice>}
      <div className="mb-3 flex flex-wrap gap-2">
        <Search label="Name, Raum oder Item suchen" value={filter.text} onChange={(text) => set({ text })} />
        <select aria-label="Raum" className="adm-select" value={filter.room} onChange={(e) => set({ room: e.target.value })}>
          <option value="">Alle Räume</option>
          {rooms.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
        <select aria-label="Typ" className="adm-select" value={filter.type} onChange={(e) => set({ type: e.target.value })}>
          <option value="">Alle Typen</option>
          <option value="licht">Alle Lichter</option>
          {Object.entries(TYPE_LABEL).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <select
          aria-label="Status"
          className="adm-select"
          value={filter.status}
          onChange={(e) => set({ status: e.target.value as Status })}
        >
          {STATUS.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
      </div>
      {chosen.length > 0 && <BulkBar chosen={chosen} onDone={() => setSelected(new Set())} />}
      {!devices && !devicesError && <Loading />}
      {devices && (
        <>
          <p className="mb-2 text-sm text-[var(--adm-muted)]">
            {count(shown.length, "Gerät", "Geräte")}
            {!filter.text && !filter.status && hidden > 0 && `, ${hidden} technische sind ausgeblendet`}
          </p>
          <div className="adm-card">
            {shown.length === 0 ? (
              <Empty>Kein Gerät passt zu dieser Auswahl.</Empty>
            ) : (
              <table className="adm-table">
                <thead>
                  <tr>
                    <th className="w-8">
                      <input
                        type="checkbox"
                        aria-label="Alle auswählen"
                        checked={chosen.length === shown.length}
                        onChange={() =>
                          setSelected(chosen.length === shown.length ? new Set() : new Set(shown.map((d) => d.id)))
                        }
                      />
                    </th>
                    <th>Name</th>
                    <th>Raum</th>
                    <th>Zustand</th>
                    <th>
                      <span className="sr-only">Bedienen</span>
                    </th>
                    <th>
                      <span className="sr-only">Bearbeiten</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((d) => (
                    <tr key={d.id}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`${d.name} auswählen`}
                          checked={selected.has(d.id)}
                          onChange={() => toggle(d.id)}
                        />
                      </td>
                      <td>
                        <div className="flex items-center gap-3">
                          <span className="adm-badge" style={{ "--tone": deviceTone(d) } as React.CSSProperties}>
                            <Icon path={deviceIcon(d)} size={20} />
                          </span>
                          <div className="min-w-0">
                            <button type="button" className="adm-link font-medium [overflow-wrap:anywhere]" onClick={() => setEditing(d.id)}>
                              {d.name}
                            </button>
                            <div className="flex flex-wrap items-center gap-1.5 text-sm text-[var(--adm-muted)]">
                              {TYPE_LABEL[d.type]}
                              <span className="min-[861px]:hidden">
                                in {d.room}: {displayState(d)}
                              </span>
                              {d.locked && <span className="adm-tag">Gesperrt</span>}
                              {!d.listed && <span className="adm-tag">Ausgeblendet</span>}
                              {d.risk === "high" && <span className="adm-tag">Fragt nach</span>}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="adm-wide">{d.room}</td>
                      <td className="adm-wide tabular-nums">{displayState(d)}</td>
                      <td>
                        <DeviceControls compact device={d} onCommand={(c) => command(d, c)} />
                      </td>
                      <td className="adm-wide w-12">
                        <Button icon={mdiPencil} label={`${d.name} bearbeiten`} onClick={() => setEditing(d.id)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
      {edited && <DeviceDialog key={edited.id} device={edited} onClose={() => setEditing(null)} />}
    </>
  );
}
