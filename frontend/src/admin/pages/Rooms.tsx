import { mdiPencil } from "@mdi/js";
import { useMemo, useState } from "react";
import { isOn } from "../../components/devices/deviceUtils";
import { api } from "../api";
import { message, useAdmin } from "../data";
import { count } from "../format";
import { hrefFor } from "../route";
import { Button, Dialog, Empty, Labeled, Loading, Notice, PageTitle } from "../ui";

interface Room {
  name: string;
  devices: number;
  lightsOn: number;
  satellites: string[];
  /** Raumnamen aus openHAB, die hier zusammenlaufen (ohne den eigenen Namen). */
  origins: string[];
}

export default function Rooms() {
  const { devices, devicesError, satellites, echoDots, rooms, reloadDevices, reloadSatellites, reloadEchoDots, toast } = useAdmin();
  const [renaming, setRenaming] = useState<{ room: string; name: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const list = useMemo(
    () =>
      rooms.map((name): Room => {
        const here = (devices ?? []).filter((d) => d.room === name);
        return {
          name,
          devices: here.filter((d) => d.listed).length,
          lightsOn: here.filter((d) => d.listed && (d.type === "light" || d.type === "dimmer") && isOn(d)).length,
          satellites: [...satellites, ...(echoDots?.devices ?? [])].filter((s) => s.room === name).map((s) => s.name),
          origins: [...new Set(here.filter((d) => !d.override.room).map((d) => d.base.room))].filter((b) => b !== name),
        };
      }),
    [rooms, devices, satellites, echoDots],
  );

  const target = renaming?.name.trim() ?? "";
  const merges = renaming !== null && target !== renaming.room && rooms.includes(target);

  const save = async () => {
    if (!renaming || !target) return;
    setBusy(true);
    try {
      await api.renameRoom(renaming.room, target);
      await Promise.all([reloadDevices(), reloadSatellites(), reloadEchoDots()]);
      toast(merges ? `„${renaming.room}“ gehört jetzt zu „${target}“.` : `Der Raum heißt jetzt „${target}“.`);
      setRenaming(null);
    } catch (e) {
      setError(message(e));
    }
    setBusy(false);
  };

  return (
    <>
      <PageTitle
        title="Räume"
        intro="Cat übernimmt die Räume aus openHAB. Einen neuen Raum legst du an, indem du ihm unter Geräte etwas zuordnest."
      />
      {devicesError && <Notice>{devicesError}</Notice>}
      {!devices && !devicesError && <Loading />}
      {devices && list.length === 0 && (
        <div className="adm-card">
          <Empty>Noch keine Räume.</Empty>
        </div>
      )}
      <div className="adm-tiles">
        {list.map((r) => (
          <section key={r.name} aria-label={r.name} className="adm-tile">
            <div>
              <div className="flex items-start justify-between gap-2">
                <a href={hrefFor("geraete", { raum: r.name })} className="adm-link text-lg font-medium [overflow-wrap:anywhere]">
                  {r.name}
                </a>
                <Button
                  icon={mdiPencil}
                  label={`${r.name} umbenennen`}
                  onClick={() => {
                    setError(null);
                    setRenaming({ room: r.name, name: r.name });
                  }}
                />
              </div>
              <div className="text-sm text-[var(--adm-muted)]">
                {r.devices ? count(r.devices, "Gerät", "Geräte") : "Nur ausgeblendete Geräte"}
                {r.lightsOn > 0 && `, ${count(r.lightsOn, "Licht", "Lichter")} an`}
              </div>
            </div>
            {(r.satellites.length > 0 || r.origins.length > 0) && (
              <div className="grid gap-1 text-sm text-[var(--adm-muted)]">
                {r.satellites.length > 0 && <span>Satellit: {r.satellites.join(", ")}</span>}
                {r.origins.length > 0 && <span>In openHAB: {r.origins.join(", ")}</span>}
              </div>
            )}
          </section>
        ))}
      </div>
      {renaming && (
        <Dialog
          title="Raum umbenennen"
          onClose={() => setRenaming(null)}
          onSubmit={() => void save()}
          footer={
            <>
              <Button onClick={() => setRenaming(null)}>Abbrechen</Button>
              <Button type="submit" tone="primary" disabled={busy || !target || target === renaming.room}>
                {merges ? "Zusammenlegen" : "Umbenennen"}
              </Button>
            </>
          }
        >
          {error && <Notice>{error}</Notice>}
          <Labeled label="Name" hint="Satelliten und gelernte Kurzbefehle dieses Raums ziehen mit um.">
            <input
              className="adm-input"
              maxLength={60}
              value={renaming.name}
              onChange={(e) => setRenaming({ ...renaming, name: e.target.value })}
            />
          </Labeled>
          {merges && (
            <Notice tone="info">
              „{target}“ gibt es schon. Beide Räume werden zu einem. Trennen kannst du sie danach nur Gerät für Gerät.
            </Notice>
          )}
        </Dialog>
      )}
    </>
  );
}
