import { mdiPencil } from "@mdi/js";
import { useMemo } from "react";
import { displayState, isOn } from "../../components/devices/deviceUtils";
import DeviceControls from "../DeviceControls";
import type { AdminDevice } from "../api";
import { useAdmin } from "../data";
import { deviceIcon, deviceTone } from "../deviceLook";
import { count } from "../format";
import { hrefFor } from "../route";
import { Empty, Icon, Loading, Notice, PageTitle } from "../ui";

const PER_ROOM = 8;
const CONTROL_TEXT = {
  readonly: "Steuern ist ausgeschaltet",
  test: "Nur Testgeräte steuerbar",
  full: "Steuern ist an",
};

/** Bedienbares zuerst, dann Messwerte; innerhalb nach Namen. */
function sortDevices(a: AdminDevice, b: AdminDevice): number {
  const rank = (d: AdminDevice) => (d.type === "sensor" ? 1 : 0);
  return rank(a) - rank(b) || a.name.localeCompare(b.name, "de");
}

function Tile({ device }: { device: AdminDevice }) {
  const { command } = useAdmin();
  const controls = <DeviceControls device={device} onCommand={(c) => command(device, c)} />;
  // Ein einzelner Schalter passt neben den Namen, alles Breitere kommt darunter.
  const inline = device.type === "light" || device.type === "switch";
  return (
    <div className="adm-tile" data-testid={`tile-${device.id}`}>
      <div className="flex items-center gap-3">
        <span className="adm-badge" style={{ "--tone": deviceTone(device) } as React.CSSProperties}>
          <Icon path={deviceIcon(device)} />
        </span>
        <div className="min-w-0 flex-1">
          <div className="truncate font-medium" title={device.name}>
            {device.name}
          </div>
          <div className="text-sm text-[var(--adm-muted)] tabular-nums">{displayState(device)}</div>
        </div>
        {inline && controls}
      </div>
      {!inline && controls}
    </div>
  );
}

function Stat({ value, label, href, bad }: { value: string; label: string; href: string; bad?: boolean }) {
  return (
    <a href={href} className="adm-card block px-4 py-3 hover:border-[var(--adm-accent)]">
      <div className={`text-xl font-semibold tabular-nums ${bad ? "text-[var(--adm-bad)]" : ""}`}>{value}</div>
      <div className="text-sm text-[var(--adm-muted)]">{label}</div>
    </a>
  );
}

export default function Home() {
  const { devices, devicesError, overview, overviewError, satellites, echoDots } = useAdmin();
  const rooms = useMemo(() => {
    const map = new Map<string, AdminDevice[]>();
    for (const d of (devices ?? []).filter((x) => x.listed)) map.set(d.room, [...(map.get(d.room) ?? []), d]);
    return [...map.entries()]
      .map(([name, list]) => [name, list.sort(sortDevices)] as const)
      .sort(([a], [b]) => a.localeCompare(b, "de"));
  }, [devices]);

  const visible = (devices ?? []).filter((d) => d.listed);
  const lights = visible.filter((d) => (d.type === "light" || d.type === "dimmer") && isOn(d)).length;
  const offline = visible.filter((d) => !d.online).length;
  const speakers = [...satellites, ...(echoDots?.devices ?? [])];
  const linked = speakers.filter((s) => s.connected).length;

  return (
    <>
      <PageTitle title="Übersicht" />
      <div className="grid gap-5">
        {(overviewError ?? devicesError) && <Notice>{overviewError ?? devicesError}</Notice>}
        {overview?.problems.map((p) => <Notice key={p}>{p}</Notice>)}
        {overview && devices && (
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat value={String(lights)} label={lights === 1 ? "Licht an" : "Lichter an"} href={hrefFor("geraete", { typ: "licht" })} />
            <Stat
              value={offline ? count(offline, "Gerät", "Geräte") : "Alle"}
              label={offline ? "nicht erreichbar" : "Geräte erreichbar"}
              bad={offline > 0}
              href={hrefFor("geraete", offline ? { status: "offline" } : {})}
            />
            <Stat
              value={speakers.length ? `${linked} von ${speakers.length}` : "Keine"}
              label="Satelliten verbunden"
              bad={linked < speakers.length}
              href={hrefFor("satelliten")}
            />
            <Stat
              value={overview.claude.enabled ? `${overview.claude.used} von ${overview.claude.limit}` : "Aus"}
              label={overview.claude.enabled ? "Fragen an Claude heute" : "Claude"}
              href={hrefFor("einstellungen")}
            />
          </div>
        )}
        {overview && overview.devices.control !== "full" && (
          <Notice tone="info">
            {CONTROL_TEXT[overview.devices.control]}.{" "}
            <a className="underline" href={hrefFor("einstellungen")}>
              Einstellung ändern
            </a>
          </Notice>
        )}
        {!devices && !devicesError && <Loading />}
        {devices && rooms.length === 0 && (
          <div className="adm-card">
            <Empty>
              Noch keine Geräte. Cat erkennt alle Geräte aus openHAB, sobald die Erkennung in devices.yaml
              eingeschaltet ist.
            </Empty>
          </div>
        )}
        {rooms.map(([name, list]) => (
          <section key={name} aria-label={name}>
            <div className="mb-2 flex items-center justify-between gap-3">
              <h2 className="text-lg font-medium">{name}</h2>
              <a
                href={hrefFor("geraete", { raum: name })}
                className="flex items-center gap-1.5 text-sm text-[var(--adm-muted)] hover:text-[var(--adm-accent)]"
              >
                <Icon path={mdiPencil} size={16} />
                {list.length > PER_ROOM ? `Alle ${list.length} Geräte` : "Bearbeiten"}
              </a>
            </div>
            <div className="adm-tiles">
              {list.slice(0, PER_ROOM).map((d) => (
                <Tile key={d.id} device={d} />
              ))}
            </div>
          </section>
        ))}
      </div>
    </>
  );
}
