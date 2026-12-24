import {
  mdiAccountVoice,
  mdiArrowLeft,
  mdiCog,
  mdiDevices,
  mdiFloorPlan,
  mdiHeartPulse,
  mdiLanguagePython,
  mdiLightningBolt,
  mdiMenu,
  mdiPalette,
  mdiRobot,
  mdiScriptTextOutline,
  mdiSchool,
  mdiStethoscope,
  mdiTextBoxOutline,
  mdiViewDashboard,
} from "@mdi/js";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ConfirmDialog from "../components/devices/ConfirmDialog";
import { useCat } from "../hooks/useCat";
import { type AdminDevice, api, espApi } from "./api";
import "./admin.css";
import { AdminContext, type AdminData, message } from "./data";
import { count } from "./format";
import Automations from "./pages/Automations";
import Devices from "./pages/Devices";
import Doctor from "./pages/Doctor";
import Home from "./pages/Home";
import Learned from "./pages/Learned";
import Logbook from "./pages/Logbook";
import QuickResponses from "./pages/QuickResponses";
import Rooms from "./pages/Rooms";
import Satellites from "./pages/Satellites";
import Scenes from "./pages/Scenes";
import Scripts from "./pages/Scripts";
import SettingsPage from "./pages/Settings";
import Skills from "./pages/Skills";
import System from "./pages/System";
import { type AdminRoute, type Page, hrefFor } from "./route";
import { Button, Icon, Notice } from "./ui";
import { useLoad } from "./useLoad";

const NAV: { title: string | null; items: { page: Page; label: string; icon: string }[] }[] = [
  { title: null, items: [{ page: "uebersicht", label: "Übersicht", icon: mdiViewDashboard }] },
  {
    title: "Zuhause",
    items: [
      { page: "geraete", label: "Geräte", icon: mdiDevices },
      { page: "raeume", label: "Räume", icon: mdiFloorPlan },
      { page: "szenarien", label: "Szenarien", icon: mdiPalette },
      { page: "automationen", label: "Automationen", icon: mdiRobot },
    ],
  },
  {
    title: "Cat",
    items: [
      { page: "quick", label: "Quick-Response", icon: mdiLightningBolt },
      { page: "skills", label: "Skills", icon: mdiScriptTextOutline },
      { page: "skripte", label: "Python-Skripte", icon: mdiLanguagePython },
      { page: "satelliten", label: "Satelliten", icon: mdiAccountVoice },
      { page: "gelerntes", label: "Gelerntes", icon: mdiSchool },
      { page: "einstellungen", label: "Einstellungen", icon: mdiCog },
    ],
  },
  {
    title: "Diagnose",
    items: [
      { page: "fehlerhilfe", label: "Fehlerhilfe", icon: mdiStethoscope },
      { page: "protokoll", label: "Protokoll", icon: mdiTextBoxOutline },
      { page: "system", label: "System", icon: mdiHeartPulse },
    ],
  },
];

const VIEWS: Record<Page, (props: { query: URLSearchParams }) => React.ReactNode> = {
  uebersicht: Home,
  geraete: Devices,
  raeume: Rooms,
  szenarien: Scenes,
  automationen: Automations,
  quick: QuickResponses,
  skills: Skills,
  skripte: Scripts,
  satelliten: Satellites,
  gelerntes: Learned,
  einstellungen: SettingsPage,
  fehlerhilfe: Doctor,
  protokoll: Logbook,
  system: System,
};

function RestartBanner({ data }: { data: AdminData }) {
  const restart = data.overview?.restart;
  const [busy, setBusy] = useState(false);
  // Nach dem Neustart ist die Verbindung neu und die Zahl wieder 0.
  useEffect(() => {
    if (!restart?.pending) setBusy(false);
  }, [restart?.pending]);
  if (!restart?.pending) return null;
  const run = async () => {
    setBusy(true);
    try {
      await api.restart();
    } catch (e) {
      setBusy(false);
      data.toast(message(e), "error");
    }
  };
  return (
    <div className="mb-5">
      <Notice tone="info">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span>
            {busy
              ? "Cat startet neu. Das dauert meist unter einer Minute."
              : `${count(restart.pending, "Einstellung gilt", "Einstellungen gelten")} erst nach einem Neustart von Cat.${
                  restart.available ? "" : " Bitte Cat von Hand neu starten."
                }`}
          </span>
          {restart.available && !busy && <Button onClick={() => void run()}>Jetzt neu starten</Button>}
        </div>
      </Notice>
    </div>
  );
}

/** Verwaltung von Cat: Seitenleiste und Seiten, angelehnt an Home Assistant (docs/admin.md). */
export default function AdminApp({
  route,
  onUnreachable,
}: {
  route: AdminRoute;
  onUnreachable: () => void;
}) {
  const { state, dispatch, send } = useCat(onUnreachable);
  const connected = state.connection === "open";
  const [menu, setMenu] = useState(false);
  const [toastText, setToast] = useState<{ text: string; tone: "info" | "error" } | null>(null);
  const main = useRef<HTMLElement>(null);

  const devices = useLoad(api.devices, [connected]);
  const satellites = useLoad(api.satellites, [connected]);
  const echoDots = useLoad(espApi.list, [connected]);
  const overview = useLoad(api.overview, [connected]);

  // Meldet der Server eine neue Geräteliste (Item in openHAB angelegt), passt die Anzahl nicht mehr.
  const listed = state.devices.length;
  const { reload: reloadDevices } = devices;
  const lastListed = useRef(listed);
  useEffect(() => {
    if (lastListed.current !== listed) void reloadDevices();
    lastListed.current = listed;
  }, [listed, reloadDevices]);

  const toast = useCallback((text: string, tone: "info" | "error" = "info") => setToast({ text, tone }), []);
  useEffect(() => {
    if (!toastText) return;
    const id = setTimeout(() => setToast(null), toastText.tone === "error" ? 8000 : 4000);
    return () => clearTimeout(id);
  }, [toastText]);

  // Fehler zu Befehlen kommen über den WebSocket.
  useEffect(() => {
    if (!state.notice) return;
    toast(state.notice, "error");
    dispatch({ kind: "dismissNotice" });
  }, [state.notice, toast, dispatch]);

  useEffect(() => {
    setMenu(false);
    if (main.current) main.current.scrollTop = 0;
  }, [route.page]);

  // Live-Zustände aus dem WebSocket über die geladene Liste legen.
  const live = useMemo(() => {
    if (!devices.data) return null;
    const now = new Map(state.devices.map((d) => [d.id, d]));
    return devices.data.map((d): AdminDevice => {
      const l = now.get(d.id);
      return l ? { ...d, state: l.state, unit: l.unit, online: l.online, controllable: l.controllable } : d;
    });
  }, [devices.data, state.devices]);

  const rooms = useMemo(() => {
    const placed = [...(live ?? []), ...(satellites.data?.satellites ?? []), ...(echoDots.data?.devices ?? [])];
    const names = placed.map((d) => d.room);
    return [...new Set(names)].sort((a, b) => a.localeCompare(b, "de"));
  }, [live, satellites.data, echoDots.data]);

  const command = useCallback(
    (device: AdminDevice, cmd: string) => {
      if (!send({ type: "device.command", id: device.id, command: cmd })) {
        toast("Keine Verbindung zu Cat, nichts gesendet.", "error");
        return;
      }
      // Technische Geräte melden ihren Zustand nicht von selbst.
      if (!device.listed) setTimeout(() => void reloadDevices(), 1200);
    },
    [send, toast, reloadDevices],
  );

  const data: AdminData = {
    connected,
    devices: live,
    devicesError: devices.error,
    reloadDevices,
    satellites: satellites.data?.satellites ?? [],
    satelliteError: satellites.error ?? satellites.data?.error ?? null,
    reloadSatellites: satellites.reload,
    echoDots: echoDots.data,
    echoDotsError: echoDots.error,
    reloadEchoDots: echoDots.reload,
    overview: overview.data,
    overviewError: overview.error,
    reloadOverview: overview.reload,
    system: state.widgets.system,
    command,
    toast,
    rooms,
  };
  const View = VIEWS[route.page];

  return (
    <AdminContext.Provider value={data}>
      <div className="adm">
        <div className="adm-topbar">
          <Button icon={mdiMenu} label="Menü" onClick={() => setMenu(true)} />
          <span className="font-medium">Cat Verwaltung</span>
        </div>
        {menu && <button type="button" aria-label="Menü schließen" className="adm-scrim" onClick={() => setMenu(false)} />}
        <nav className="adm-side" aria-label="Verwaltung" data-open={menu}>
          <div className="px-3 pt-1 pb-3">
            <div className="text-lg font-semibold">Cat</div>
            <div className="text-sm text-[var(--adm-muted)]">Verwaltung</div>
          </div>
          {NAV.map((group) => (
            <div key={group.title ?? "start"} className="mb-3">
              {group.title && <div className="px-3 pb-1 text-sm text-[var(--adm-muted)]">{group.title}</div>}
              {group.items.map((item) => (
                <a
                  key={item.page}
                  href={hrefFor(item.page)}
                  className="adm-nav"
                  aria-current={route.page === item.page ? "page" : undefined}
                  onClick={() => setMenu(false)}
                >
                  <Icon path={item.icon} />
                  {item.label}
                </a>
              ))}
            </div>
          ))}
          <a href="#/" className="adm-nav border-t border-[var(--adm-line)]">
            <Icon path={mdiArrowLeft} />
            Zurück zu Cat
          </a>
        </nav>
        <main ref={main} className="adm-main">
          <div className="mx-auto max-w-[76rem] p-4 sm:p-6">
            {state.connection === "closed" && (
              <div className="mb-5">
                <Notice>Die Verbindung zu Cat ist weg. Ich verbinde neu, die Anzeige kann veraltet sein.</Notice>
              </div>
            )}
            <RestartBanner data={data} />
            <View key={route.page} query={route.query} />
          </div>
        </main>
        {toastText && (
          <div className="fixed inset-x-4 bottom-20 z-50 mx-auto max-w-md rounded-xl bg-[#0c1218] shadow-2xl">
            <Notice tone={toastText.tone}>{toastText.text}</Notice>
          </div>
        )}
        {state.confirm && (
          <ConfirmDialog
            confirm={state.confirm}
            onAnswer={(approved) => {
              send({ type: "confirm.response", id: state.confirm?.id ?? "", approved });
              dispatch({ kind: "confirmClose" });
            }}
          />
        )}
      </div>
    </AdminContext.Provider>
  );
}
