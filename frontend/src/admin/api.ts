// Schnittstelle der Verwaltung, Gegenstück zu backend/src/cat/api_admin.py (docs/admin.md).
import type { ControlMode, DeviceInfo, DeviceType, Risk } from "../protocol";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(url, {
      method,
      credentials: "same-origin",
      ...(body === undefined
        ? {}
        : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    });
  } catch {
    throw new ApiError("Cat ist gerade nicht erreichbar.", 0);
  }
  if (resp.ok) return (await resp.json()) as T;
  let message = `Das hat nicht geklappt (Fehler ${resp.status}).`;
  if (resp.status === 401) message = "Deine Sitzung ist abgelaufen. Bitte neu anmelden.";
  else {
    try {
      const { detail } = (await resp.json()) as { detail?: unknown };
      if (typeof detail === "string") message = detail;
      else if (resp.status === 422) message = "Bitte prüfe deine Eingaben.";
    } catch {
      // keine JSON-Antwort
    }
  }
  throw new ApiError(message, resp.status);
}

const seg = encodeURIComponent;

export interface Overview {
  version: string;
  started_at: number;
  problems: string[];
  devices: { control: ControlMode; total: number; listed: number; offline: number; backends: string[] };
  voice: { enabled: boolean; ready: boolean; error: string | null };
  model: { name: string; offline: boolean };
  claude: { enabled: boolean; used: number; limit: number; blocked: string | null };
  plugins: { name: string; enabled: boolean; running: boolean }[];
  pending_plugins: string[];
  secrets: { name: string; set: boolean }[];
  lan_only: boolean;
  restart: { available: boolean; pending: number };
}

export interface DeviceOverride {
  name?: string;
  room?: string;
  type?: "light" | "switch";
  risk?: Risk;
  listed?: boolean;
  locked?: boolean;
  synonyms?: string[];
}

export interface AdminDevice extends DeviceInfo {
  item: string;
  backend: string;
  source: "manual" | "discovered";
  listed: boolean;
  locked: boolean;
  can_control: boolean;
  base: { name: string; room: string; type: DeviceType; risk: Risk; listed: boolean };
  synonyms: string[];
  override: DeviceOverride;
}

export interface SceneRow {
  area: string;
  number: number;
  name: string;
  trigger: string;
}

/** Schritte wie im Backend (skills/model.py). Geräte und Skripte stehen als id oder Name darin. */
export type Step =
  | { do: "set"; device: string | string[]; command: string }
  | { do: "get"; device: string; into: string }
  | { do: "say"; text: string }
  | { do: "wait"; seconds: number }
  | { do: "scene"; name: string }
  | { do: "weather" }
  | { do: "assistant"; command: string }
  | { do: "python"; code: string; into: string; note?: string }
  | { do: "script"; script: string; args: Record<string, string>; into: string }
  | { do: "write"; prompt: string; into: string }
  | { do: "if"; left: string; op: Op; right: string; then: Step[]; else: Step[] }
  | { do: "repeat"; times: number; steps: Step[] };
export type Op = "==" | "!=" | "<" | "<=" | ">" | ">=";
export type Trigger =
  | { kind: "time"; at: string; days: string[] }
  | { kind: "device"; device: string; op: Op; value: string };

export interface SkillEdit {
  name: string;
  phrases: string[];
  triggers: Trigger[];
  steps: Step[];
}

export interface QuickEdit {
  name: string;
  phrases: string[];
  replies: string[];
  steps: Step[];
  creative: boolean;
}

export interface QuickRow extends QuickEdit {
  id: string;
  enabled: boolean;
  origin: "user" | "claude";
  variants: string[];
  uses: number;
  last_used: number | null;
  does: string[];
  needs_value: boolean;
}

export interface QuickBuiltin {
  areas: { key: string; label: string; examples: string[]; fixed: boolean; on: boolean }[];
  creative: boolean;
  replies: { kind: string; label: string; texts: string[]; changed: boolean; variants: string[] }[];
}

export interface QuickProposal {
  status: "open" | "accepted" | "rejected";
  entries: { name: string; phrases: string[]; replies: string[]; does: string[]; trial: string }[];
  scripts: { name: string; description: string; code: string; trial: string }[];
  delete: string[];
}

export interface ChatMessage {
  id: string;
  role: "user" | "claude" | "error";
  text: string;
}

/** Ein Chat mit Claude in der Verwaltung. */
export interface ChatBase<M extends ChatMessage> {
  busy: boolean;
  /** Warum Claude gerade nicht gefragt werden kann, sonst null. */
  blocked: string | null;
  used: number;
  limit: number;
  messages: M[];
}

export type QuickChat = ChatBase<ChatMessage & { proposal: QuickProposal | null }>;

export interface DoctorMessage extends ChatMessage {
  /** Was Claude sich für die Antwort angesehen hat. */
  looked: string[];
  /** Fehlerbericht zum Weitergeben, sonst leer. */
  report: string;
  proposal: {
    status: "open" | "accepted" | "rejected";
    steps: string[];
    results: { ok: boolean; text: string }[];
  } | null;
}

export interface DoctorChat extends ChatBase<DoctorMessage> {
  /** Was gerade passiert, leer wenn nichts läuft. */
  activity: string;
}

export interface ScriptParam {
  name: string;
  kind: "text" | "zahl" | "janein";
  required: boolean;
  default: string;
}

export interface ScriptEdit {
  name: string;
  description: string;
  code: string;
}

export interface ScriptRow extends ScriptEdit {
  id: string;
  origin: "user" | "claude";
  params: ScriptParam[];
  updated: number;
  used_by: string[];
}

export interface ScriptTrial {
  ok: boolean;
  text: string;
  fields: Record<string, string>;
  printed: string;
  duration_ms: number;
}

export interface SkillRow {
  id: string;
  name: string;
  phrases: string[];
  starts: string;
  steps: string[];
  code: string[];
  wish: string;
  origin: "local" | "claude";
  status: "active" | "paused" | "wish";
  running: boolean;
  edit: SkillEdit;
  needs_value: boolean;
  runs: number;
  last_run: number | null;
  last_error: string;
}

export interface AutomationRow {
  name: string;
  count: number;
  enabled: number;
}

export interface SatelliteRow {
  id: string;
  name: string;
  room: string;
  kind: string;
  connected: boolean;
  since: number | null;
  last_seen: number | null;
}

export interface SettingField {
  key: string;
  group: string;
  label: string;
  help: string;
  kind: "bool" | "int" | "float" | "text" | "choice";
  live: boolean;
  options: { value: string; label: string }[];
  min: number | null;
  max: number | null;
  unit: string;
  optional: boolean;
  value: SettingValue;
  default: SettingValue;
  changed: boolean;
  pending: boolean;
}
export type SettingValue = string | number | boolean | null;

export interface AuditRow {
  ts: string;
  source: string;
  tool: string;
  params: Record<string, unknown>;
  ok: boolean;
  result: unknown;
  device_name: string | null;
}

export const api = {
  overview: () => call<Overview>("GET", "/api/admin/overview"),
  restart: () => call<unknown>("POST", "/api/admin/restart"),
  devices: () => call<AdminDevice[]>("GET", "/api/admin/devices"),
  saveDevice: (id: string, body: DeviceOverride) =>
    call<AdminDevice>("PUT", `/api/admin/devices/${seg(id)}`, body),
  refreshDevices: () => call<{ devices: number }>("POST", "/api/admin/devices/refresh"),
  renameRoom: (room: string, name: string) =>
    call<unknown>("POST", "/api/admin/rooms/rename", { room, name }),
  scenes: () => call<SceneRow[]>("GET", "/api/admin/scenes"),
  startScene: (trigger: string) =>
    call<{ message: string }>("POST", "/api/admin/scenes/start", { trigger }),
  skills: () => call<SkillRow[]>("GET", "/api/skills"),
  runSkill: (id: string) => call<{ message: string }>("POST", `/api/skills/${seg(id)}/run`),
  stopSkill: (id: string) => call<unknown>("POST", `/api/skills/${seg(id)}/stop`),
  enableSkill: (id: string, enabled: boolean) => call<unknown>("PATCH", `/api/skills/${seg(id)}`, { enabled }),
  deleteSkill: (id: string) => call<unknown>("DELETE", `/api/skills/${seg(id)}`),
  createSkill: (body: SkillEdit) => call<SkillRow>("POST", "/api/skills", body),
  saveSkill: (id: string, body: SkillEdit) => call<SkillRow>("PUT", `/api/skills/${seg(id)}`, body),
  quick: () => call<{ enabled: boolean; entries: QuickRow[]; builtin: QuickBuiltin }>("GET", "/api/quick"),
  createQuick: (body: QuickEdit) => call<QuickRow>("POST", "/api/quick", body),
  saveQuick: (id: string, body: QuickEdit) => call<QuickRow>("PUT", `/api/quick/${seg(id)}`, body),
  enableQuick: (id: string, enabled: boolean) => call<QuickRow>("PATCH", `/api/quick/${seg(id)}`, { enabled }),
  deleteQuick: (id: string) => call<unknown>("DELETE", `/api/quick/${seg(id)}`),
  runQuick: (id: string) => call<{ message: string }>("POST", `/api/quick/${seg(id)}/run`),
  testQuick: (text: string) =>
    call<{ stage: "quick" | "ki"; by: string; detail: string }>("POST", "/api/quick/test", { text }),
  saveBuiltin: (body: { off: string[]; creative: boolean; replies: Record<string, string[]> }) =>
    call<QuickBuiltin>("PUT", "/api/quick/builtin", body),
  dropVariant: (where: string, text: string) =>
    call<unknown>("POST", "/api/quick/variants/delete", { where, text }),
  quickChat: () => call<QuickChat>("GET", "/api/quick-chat"),
  sendQuickChat: (text: string) => call<QuickChat>("POST", "/api/quick-chat", { text }),
  clearQuickChat: () => call<QuickChat>("DELETE", "/api/quick-chat"),
  decideQuickChat: (id: string, verdict: "accept" | "reject") =>
    call<QuickChat>("POST", `/api/quick-chat/${seg(id)}/${verdict}`),
  doctorChat: () => call<DoctorChat>("GET", "/api/doctor"),
  sendDoctorChat: (text: string) => call<DoctorChat>("POST", "/api/doctor", { text }),
  clearDoctorChat: () => call<DoctorChat>("DELETE", "/api/doctor"),
  decideDoctorChat: (id: string, verdict: "accept" | "reject") =>
    call<DoctorChat>("POST", `/api/doctor/${seg(id)}/${verdict}`),
  scripts: () => call<{ scripts: ScriptRow[]; sandbox: boolean }>("GET", "/api/scripts"),
  createScript: (body: ScriptEdit) => call<ScriptRow>("POST", "/api/scripts", body),
  saveScript: (id: string, body: ScriptEdit) => call<ScriptRow>("PUT", `/api/scripts/${seg(id)}`, body),
  deleteScript: (id: string) => call<unknown>("DELETE", `/api/scripts/${seg(id)}`),
  scriptParams: (code: string) =>
    call<{ params: ScriptParam[]; error: string | null }>("POST", "/api/scripts/params", { code }),
  runScript: (code: string, args: Record<string, string>) =>
    call<ScriptTrial>("POST", "/api/scripts/run", { code, args }),
  automations: () =>
    call<{ error: string | null; automations: AutomationRow[] }>("GET", "/api/admin/automations"),
  satellites: () =>
    call<{ satellites: SatelliteRow[]; error: string | null }>("GET", "/api/satellites"),
  createSatellite: (body: { name: string; room: string; kind: string }) =>
    call<{ id: string; token: string }>("POST", "/api/satellites", body),
  saveSatellite: (id: string, body: { name: string; room: string; kind: string }) =>
    call<unknown>("PATCH", `/api/satellites/${seg(id)}`, body),
  rotateToken: (id: string) =>
    call<{ id: string; token: string }>("POST", `/api/satellites/${seg(id)}/token`),
  deleteSatellite: (id: string) => call<unknown>("DELETE", `/api/satellites/${seg(id)}`),
  announce: (id: string, text: string) =>
    call<unknown>("POST", `/api/satellites/${seg(id)}/announce`, { text }),
  settings: () =>
    call<{ error: string | null; fields: SettingField[] }>("GET", "/api/admin/settings"),
  saveSettings: (values: Record<string, SettingValue>, reset: string[], password?: string) =>
    call<{ fields: SettingField[] }>("PATCH", "/api/admin/settings", { values, reset, password }),
  audit: (params: { q: string; source: string; failed: boolean }) =>
    call<{ entries: AuditRow[]; sources: string[] }>(
      "GET",
      `/api/admin/audit?${new URLSearchParams({
        q: params.q,
        source: params.source,
        failed: String(params.failed),
      })}`,
    ),
};

// --- Echo Dot mit techo5 (ESPHome-Protokoll, eigenes Paket im Backend) ---

export interface EspDevice {
  id: string;
  name: string;
  room: string;
  host: string;
  port: number;
  has_key: boolean;
  connected: boolean;
  since: number | null;
  error: string | null;
  model: string | null;
  firmware: string | null;
  wake_words: { id: string; phrase: string }[];
  active_wake_words: string[];
  max_wake_words: number;
}

export interface EspEntity {
  /** Undurchsichtig, unverändert in die Adresse setzen. */
  key: string;
  type:
    | "switch"
    | "number"
    | "select"
    | "button"
    | "sensor"
    | "binary_sensor"
    | "text_sensor"
    | "media_player"
    | "update";
  name: string;
  category?: string | null;
  state: string | number | boolean | null;
  unit?: string | null;
  min?: number | null;
  max?: number | null;
  step?: number | null;
  options?: string[] | null;
  volume?: number | null;
  muted?: boolean | null;
  current_version?: string | null;
  latest_version?: string | null;
  progress?: number | null;
}

export interface EspEdit {
  name: string;
  room: string;
  host: string;
  port?: number;
  key?: string;
}

const esp = (id: string) => `/api/esphome/${seg(id)}`;

export const espApi = {
  /** null: Dieses Backend kennt noch keine Echo Dots. */
  async list(): Promise<{ devices: EspDevice[]; error: string | null } | null> {
    try {
      return await call("GET", "/api/esphome");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },
  create: (body: EspEdit & { id: string }) => call<unknown>("POST", "/api/esphome", body),
  save: (id: string, body: Partial<EspEdit>) => call<unknown>("PATCH", esp(id), body),
  remove: (id: string) => call<unknown>("DELETE", esp(id)),
  wakeWords: (id: string, active: string[]) =>
    call<unknown>("PUT", `${esp(id)}/wake-words`, { active }),
  entities: (id: string) => call<{ entities: EspEntity[] }>("GET", `${esp(id)}/entities`),
  setEntity: (id: string, key: EspEntity["key"], value: unknown) =>
    call<unknown>("POST", `${esp(id)}/entities/${seg(key)}`, { value }),
  announce: (id: string, text: string) => call<unknown>("POST", `${esp(id)}/announce`, { text }),
};
