import { mdiRefresh } from "@mdi/js";
import { useEffect, useState } from "react";
import { type AuditRow, api } from "../api";
import { useAdmin } from "../data";
import { Button, Card, Empty, Loading, Notice, PageTitle, Row, Search } from "../ui";
import { useLoad } from "../useLoad";

const SOURCE: Record<string, string> = {
  agent: "Sprachmodell",
  ui: "Oberfläche",
  claude: "Claude",
  scene: "Szenario",
  teach: "Korrektur",
  learned: "Kurzbefehl",
  skill: "Skill",
  assistant: "Alltagsfunktion",
};
const TOOL: Record<string, string> = {
  set_state: "Gerät geschaltet",
  get_state: "Zustand gelesen",
  list_devices: "Geräte nachgesehen",
  list_automations: "Automationen nachgesehen",
  echo: "Echo gesteuert",
  confirm: "Bestätigung",
  scene: "Szenario gestartet",
  get_weather: "Wetter abgefragt",
  ask_claude: "Claude gefragt",
  device_edit: "Gerät angepasst",
  room_rename: "Raum umbenannt",
  settings_edit: "Einstellungen geändert",
  satellite_create: "Satellit angelegt",
  satellite_edit: "Satellit geändert",
  satellite_token: "Neues Token",
  satellite_delete: "Satellit entfernt",
  satellite_announce: "Durchsage",
  restart: "Neustart",
  learned_forget: "Kurzbefehl vergessen",
  skill_build: "Skill gebaut",
  skill_save: "Skill gespeichert",
  skill_run: "Skill ausgeführt",
  skill_pause: "Skill pausiert oder aktiviert",
  skill_delete: "Skill gelöscht",
  lexicon_delete: "Begriff vergessen",
  memory_delete: "Notiz gelöscht",
  filler_delete: "Füllsatz gelöscht",
  people_forget: "Person vergessen",
  people_forget_voice: "Stimme gelöscht",
  file_upload: "Datei abgelegt",
  file_delete: "Datei gelöscht",
};

const ASSISTANT: Record<string, string> = {
  timer: "Timer",
  alarm: "Wecker",
  reminder: "Erinnerung",
  list: "Liste",
  switch: "Geplante Schaltung",
  announce: "Durchsage",
  volume: "Lautstärke",
  calendar: "Kalender",
  radio: "Radio",
  ring: "Klingeln beendet",
  media: "Wiedergabe am Echo",
  sound: "Klang am Echo",
  microphone: "Mikrofon am Echo",
  shutter: "Rollladen angehalten",
};

/** "assistant.timer_set" -> "Timer" */
function toolName(tool: string): string {
  const [area, action] = tool.split(".");
  if (area === "assistant" && action) return ASSISTANT[action.replace(/_.*/, "")] ?? "Alltagsfunktion";
  return TOOL[tool] ?? tool;
}

/** Python schreibt "+0100", Browser verlangen "+01:00". */
export function logTime(ts: string): Date {
  return new Date(ts.replace(/([+-]\d{2})(\d{2})$/, "$1:$2"));
}

export function details(row: AuditRow): string {
  const parts = Object.entries(row.params ?? {})
    .filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && v.length === 0))
    .map(([k, v]) => {
      const text = typeof v === "string" ? v : JSON.stringify(v);
      return k === "device" ? (row.device_name ?? text) : k === "command" ? text : `${k}: ${text}`;
    });
  return parts.join(", ");
}

export default function Logbook() {
  const { connected } = useAdmin();
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [source, setSource] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const id = setTimeout(() => setQ(text), 300);
    return () => clearTimeout(id);
  }, [text]);
  const { data, error, reload } = useLoad(() => api.audit({ q, source, failed }), [connected, q, source, failed]);

  const days = new Map<string, AuditRow[]>();
  for (const row of data?.entries ?? []) {
    const day = logTime(row.ts).toLocaleDateString("de-DE", { weekday: "long", day: "numeric", month: "long" });
    days.set(day, [...(days.get(day) ?? []), row]);
  }

  return (
    <>
      <PageTitle title="Protokoll" intro="Alles, was Cat ausgeführt hat oder was hier geändert wurde, neueste zuerst.">
        <Button icon={mdiRefresh} onClick={() => void reload()}>
          Aktualisieren
        </Button>
      </PageTitle>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Search label="Im Protokoll suchen" value={text} onChange={setText} />
        <select aria-label="Auslöser" className="adm-select" value={source} onChange={(e) => setSource(e.target.value)}>
          <option value="">Alle Auslöser</option>
          {(data?.sources ?? []).map((s) => (
            <option key={s} value={s}>
              {SOURCE[s] ?? s}
            </option>
          ))}
        </select>
        <label className="flex min-h-10 items-center gap-2 text-sm">
          <input type="checkbox" checked={failed} onChange={(e) => setFailed(e.target.checked)} />
          Nur Fehlgeschlagenes
        </label>
      </div>
      <div className="grid gap-4">
        {error && <Notice>{error}</Notice>}
        {!data && !error && <Loading />}
        {data?.entries.length === 0 && (
          <Card>
            <Empty>Keine Einträge zu dieser Auswahl.</Empty>
          </Card>
        )}
        {[...days].map(([day, rows]) => (
          <Card key={day} title={day} flush>
            <ul>
              {rows.map((row, i) => (
                <Row
                  // Einträge haben keine Kennung; die Reihenfolge ist je Abfrage fest.
                  key={`${row.ts}-${i}`}
                  icon={
                    <time dateTime={row.ts} className="w-12 shrink-0 self-start text-sm text-[var(--adm-muted)] tabular-nums">
                      {logTime(row.ts).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })}
                    </time>
                  }
                  title={
                    <>
                      <span className="font-medium">{toolName(row.tool)}</span>
                      {details(row) && <span className="text-[var(--adm-muted)]"> {details(row)}</span>}
                    </>
                  }
                  sub={typeof row.result === "string" ? row.result : JSON.stringify(row.result)}
                >
                  {!row.ok && <span className="adm-tag !text-[var(--adm-bad)]">Fehlgeschlagen</span>}
                  <span className="adm-tag">{SOURCE[row.source] ?? row.source}</span>
                </Row>
              ))}
            </ul>
          </Card>
        ))}
      </div>
    </>
  );
}
