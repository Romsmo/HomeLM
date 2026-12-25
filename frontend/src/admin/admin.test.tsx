import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import App from "../App";
import type { AdminDevice, SettingField } from "./api";
import { logTime } from "./pages/Logbook";
import { draftOf, overrideFrom } from "./pages/DeviceDialog";
import { filterDevices } from "./pages/Devices";
import { idFrom } from "./pages/EchoDots";
import { configFor } from "./pages/Satellites";
import { parseEdit } from "./pages/Settings";
import { ago, parseNumber } from "./format";
import { parseRoute } from "./route";

function device(part: Partial<AdminDevice> = {}): AdminDevice {
  const base = { name: "Deckenlicht", room: "Küche", type: "light", risk: "low", listed: true } as const;
  return {
    ...base,
    id: "licht",
    state: "OFF",
    unit: null,
    online: true,
    controllable: true,
    test: false,
    item: "Hue_1",
    backend: "openhab",
    source: "discovered",
    locked: false,
    can_control: true,
    base,
    synonyms: [],
    override: {},
    ...part,
  };
}

function field(part: Partial<SettingField> = {}): SettingField {
  return {
    key: "device_control",
    group: "Geräte",
    label: "Gerätesteuerung",
    help: "",
    kind: "choice",
    live: true,
    options: [
      { value: "readonly", label: "Nur lesen" },
      { value: "full", label: "Alles" },
    ],
    min: null,
    max: null,
    unit: "",
    optional: false,
    value: "readonly",
    default: "readonly",
    changed: false,
    pending: false,
    ...part,
  };
}

const OVERVIEW = {
  version: "1",
  started_at: 0,
  problems: [],
  devices: { control: "full", total: 1, listed: 1, offline: 0, backends: ["openhab"] },
  voice: { enabled: true, ready: true, error: null },
  model: { name: "qwen", offline: false },
  claude: { enabled: true, used: 3, limit: 25, blocked: null },
  plugins: [],
  pending_plugins: [],
  secrets: [],
  lan_only: true,
  restart: { available: true, pending: 0 },
};

class FakeSocket {
  static OPEN = 1;
  static last: FakeSocket;
  readyState = 1;
  sent: unknown[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor() {
    FakeSocket.last = this;
    setTimeout(() => this.onopen?.(), 0);
  }
  send(raw: string) {
    this.sent.push(JSON.parse(raw));
  }
  close() {}
}

type Reply = { status?: number; body: unknown };
let calls: { method: string; url: string; body: unknown }[];

function serve(routes: Record<string, (body: never) => Reply>) {
  calls = [];
  const defaults: Record<string, () => Reply> = {
    "GET /api/me": () => ({ body: {} }),
    "GET /api/admin/overview": () => ({ body: OVERVIEW }),
    "GET /api/admin/devices": () => ({ body: [device()] }),
    "GET /api/satellites": () => ({ body: { satellites: [], error: null } }),
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const body: unknown = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, url, body });
      const route = `${method} ${url.split("?")[0]}`;
      const reply = (routes[route] ?? defaults[route])?.(body as never) ?? { status: 404, body: { detail: "Not Found" } };
      return new Response(JSON.stringify(reply.body), { status: reply.status ?? 200 });
    }),
  );
}

async function open(page: string) {
  window.location.hash = `#/verwaltung/${page}`;
  render(<App />);
  await screen.findByRole("navigation", { name: "Verwaltung" }, { timeout: 5000 });
}

beforeEach(() => vi.stubGlobal("WebSocket", FakeSocket));
afterEach(() => {
  vi.unstubAllGlobals();
  window.location.hash = "";
});

describe("Hilfen", () => {
  it("liest Adressen und lässt fremde Hashes in Ruhe", () => {
    expect(parseRoute("")).toBeNull();
    expect(parseRoute("#/verwaltungsrat")).toBeNull();
    expect(parseRoute("#/verwaltung")?.page).toBe("uebersicht");
    const route = parseRoute("#/verwaltung/geraete?raum=K%C3%BCche");
    expect([route?.page, route?.query.get("raum")]).toEqual(["geraete", "Küche"]);
  });

  it("speichert nur Abweichungen vom Original", () => {
    expect(overrideFrom(device(), draftOf(device()))).toEqual({});
    const d = device({ name: "Kochlicht", room: "Unten", override: { name: "Kochlicht" } });
    // Der Raum wurde nur umbenannt, das ist keine Anpassung dieses Geräts.
    expect(overrideFrom(d, draftOf(d))).toEqual({ name: "Kochlicht" });
    const draft = { ...draftOf(d), locked: true, confirm: true, listed: false, synonyms: "a, ,b", asLight: false };
    expect(overrideFrom(d, draft)).toEqual({
      name: "Kochlicht",
      locked: true,
      risk: "high",
      listed: false,
      synonyms: ["a", "b"],
      type: "switch",
    });
  });

  it("zeigt technische Geräte erst bei Suche oder Filter", () => {
    const all = [device(), device({ id: "t", name: "Status", listed: false })];
    const none = { text: "", room: "", type: "", status: "" } as const;
    const ids = (f: object) => filterDevices(all, { ...none, ...f }).map((d) => d.id);
    expect(ids({})).toEqual(["licht"]);
    expect(ids({ text: "status" })).toEqual(["t"]);
    expect(ids({ status: "ausgeblendet" })).toEqual(["t"]);
  });

  it("prüft Zahlen mit deutschem Komma", () => {
    const f = field({ kind: "float", min: 0.3, max: 3 });
    expect(parseEdit(f, "1,5")).toEqual({ value: 1.5 });
    expect(parseEdit(f, "9")).toEqual({ error: "Erlaubt ist 0,3 bis 3." });
    expect(parseEdit(f, "abc")).toHaveProperty("error");
    expect(parseEdit({ ...f, optional: true }, "")).toEqual({ value: null });
    expect(parseNumber("1e5")).toBeNull();
  });

  it("bildet Zeiten, Kennungen und Konfiguration", () => {
    expect(ago(0, 7_200_000)).toBe("vor 2 Stunden");
    expect(logTime("2026-12-22T17:00:00+0100").toISOString()).toBe("2026-12-22T16:00:00.000Z");
    expect(idFrom("Küche links", ["kueche-links"])).toBe("kueche-links-2");
    expect(configFor("t", "pi", 'Bad "oben"')).toContain('room: "Bad \\"oben\\""');
  });
});

describe("Verwaltung", () => {
  it("schaltet ein Gerät über die Übersicht", async () => {
    serve({});
    await open("uebersicht");
    fireEvent.click(await screen.findByRole("switch", { name: "Deckenlicht einschalten" }));
    expect(FakeSocket.last.sent).toContainEqual({ type: "device.command", id: "licht", command: "on" });
    // Der neue Zustand kommt live.
    const live = { ...device(), state: "ON" };
    act(() =>
      FakeSocket.last.onmessage?.({
        data: JSON.stringify({ type: "device.list", control: "full", error: null, devices: [live] }),
      }),
    );
    expect(await screen.findByRole("switch", { name: "Deckenlicht ausschalten" })).toBeInTheDocument();
  });

  it("zeigt den Grund, wenn ein Gerät nicht gespeichert wird, und behält die Eingabe", async () => {
    serve({
      "PUT /api/admin/devices/licht": () => ({ status: 409, body: { detail: "Im Raum „Küche“ heißt schon ein Gerät so." } }),
    });
    await open("geraete");
    fireEvent.click(await screen.findByRole("button", { name: "Deckenlicht bearbeiten" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Stehlampe" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Speichern" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("heißt schon ein Gerät so");
    expect(within(dialog).getByLabelText("Name")).toHaveValue("Stehlampe");
  });

  it("fragt nach dem Passwort, bevor Cat mehr schalten darf", async () => {
    serve({
      "GET /api/admin/settings": () => ({ body: { error: null, fields: [field()] } }),
      "PATCH /api/admin/settings": (body: { password?: string }) =>
        body.password === "geheim"
          ? { body: { fields: [field({ value: "full", changed: true })] } }
          : { status: 403, body: { detail: "Falsches Passwort." } },
    });
    await open("einstellungen");
    fireEvent.change(await screen.findByLabelText("Gerätesteuerung"), { target: { value: "full" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    const input = await screen.findByLabelText("Dein Cat-Passwort");
    expect(screen.queryByText("Falsches Passwort.")).not.toBeInTheDocument();
    fireEvent.change(input, { target: { value: "falsch" } });
    fireEvent.click(screen.getByRole("button", { name: "Bestätigen" }));
    expect(await screen.findByText("Falsches Passwort.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Dein Cat-Passwort"), { target: { value: "geheim" } });
    fireEvent.click(screen.getByRole("button", { name: "Bestätigen" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({ values: { device_control: "full" } });
    expect(screen.queryByText(/noch nicht gespeichert/)).not.toBeInTheDocument();
  });

  it("zeigt das Token eines neuen Satelliten genau einmal", async () => {
    serve({ "POST /api/satellites": () => ({ body: { id: "kueche", token: "GEHEIMTOKEN" } }) });
    await open("satelliten");
    fireEvent.click(await screen.findByRole("button", { name: "Hinzufügen" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Küche" } });
    fireEvent.change(within(dialog).getByLabelText(/^Raum/), { target: { value: "Küche" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Hinzufügen" }));
    expect(await screen.findByText(/GEHEIMTOKEN/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ich habe ihn gespeichert" }));
    expect(screen.queryByText(/GEHEIMTOKEN/)).not.toBeInTheDocument();
    // Ohne Unterstützung im Backend ist von Echo Dots nichts zu sehen.
    expect(screen.queryByText("Echo Dots")).not.toBeInTheDocument();
  });

  it("bedient einen Echo Dot", async () => {
    const dot = {
      id: "bad", name: "Bad", room: "Bad", host: "192.168.0.50", port: 6053, has_key: true, connected: true,
      since: null, error: null, model: null, firmware: null, active_wake_words: ["a"], max_wake_words: 1,
      wake_words: [{ id: "a", phrase: "Alexa" }, { id: "b", phrase: "Okay Nabu" }],
    };
    const base = { state: null, category: null };
    serve({
      "GET /api/esphome": () => ({ body: { devices: [dot], error: null } }),
      "GET /api/esphome/bad/entities": () => ({
        body: {
          entities: [
            { ...base, key: "0-1", type: "media_player", name: "Lautsprecher", volume: 0.4, muted: false },
            { ...base, key: "0-2", type: "update", name: "Firmware", state: "idle", current_version: "1", latest_version: "2" },
          ],
        },
      }),
      "PUT /api/esphome/bad/wake-words": () => ({ body: {} }),
      "POST /api/esphome/bad/entities/0-1": () => ({ body: {} }),
      "POST /api/esphome/bad/entities/0-2": () => ({ body: {} }),
    });
    await open("uebersicht");
    expect(await screen.findByText("1 von 1")).toBeInTheDocument();
    await open("satelliten");
    fireEvent.click(await screen.findByRole("button", { name: "Bad einstellen" }));
    fireEvent.click(await screen.findByRole("button", { name: "Stummschalten" }));
    await waitFor(() => expect(calls.at(-1)?.url).toBe("/api/esphome/bad/entities"));
    expect(calls).toContainEqual({ method: "POST", url: "/api/esphome/bad/entities/0-1", body: { value: { muted: true } } });
    // Das letzte aktive Wort geht nicht aus, ein anderes löst es ab.
    expect(screen.getByRole("switch", { name: "Alexa" })).toBeDisabled();
    fireEvent.click(screen.getByRole("switch", { name: "Okay Nabu" }));
    await waitFor(() =>
      expect(calls).toContainEqual({ method: "PUT", url: "/api/esphome/bad/wake-words", body: { active: ["b"] } }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Firmware: Installieren" }));
    expect(calls.some((c) => c.url.endsWith("0-2"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Firmware: Wirklich installieren" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("0-2"))).toBe(true));
  });
});
