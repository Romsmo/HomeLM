import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { type AdminDevice, ApiError, type QuickBuiltin, type QuickChat, type QuickRow, type ScriptRow, type SkillRow, api } from "./api";
import { AdminContext, type AdminData } from "./data";
import QuickResponses from "./pages/QuickResponses";
import Scripts from "./pages/Scripts";
import SkillEditor from "./pages/SkillEditor";

const ENTRY: QuickRow = {
  id: "e1",
  name: "Filmabend",
  phrases: ["Filmabend"],
  replies: ["Viel Spaß!"],
  steps: [{ do: "set", device: "flur", command: "off" }],
  creative: true,
  enabled: true,
  origin: "user",
  variants: ["Genieß den Film!"],
  uses: 0,
  last_used: null,
  does: ["'Flurlicht' ausschalten"],
  needs_value: false,
};
const BUILTIN: QuickBuiltin = {
  areas: [
    { key: "geraete", label: "Geräte schalten", examples: ["Flurlicht an"], fixed: false, on: true },
    { key: "wetter", label: "Wetter", examples: ["Wie wird das Wetter"], fixed: false, on: false },
    { key: "zeit", label: "Timer und Wecker", examples: [], fixed: true, on: true },
  ],
  creative: true,
  replies: [{ kind: "on", label: "einschalten", texts: ["{geraet} ist an."], changed: false, variants: [] }],
};
const SCRIPT: ScriptRow = {
  id: "s1",
  name: "Würfel",
  description: "",
  code: "def main(seiten: int = 6): return seiten",
  origin: "user",
  params: [{ name: "seiten", kind: "zahl", required: false, default: "6" }],
  updated: 0,
  used_by: [],
};
const DEVICES = [
  { id: "flur", name: "Flurlicht", room: "Flur", type: "light", can_control: true },
  { id: "rollo", name: "Rollo", room: "Bad", type: "shutter", can_control: true },
  { id: "temp", name: "Temperatur", room: "Bad", type: "sensor", can_control: false },
] as AdminDevice[];
const CHAT: QuickChat = { busy: false, blocked: null, used: 1, limit: 30, messages: [] };

const toast = vi.fn();
function show(node: React.ReactNode) {
  render(
    <AdminContext.Provider value={{ connected: true, toast, devices: DEVICES } as unknown as AdminData}>
      {node}
    </AdminContext.Provider>,
  );
}
const page = (tab: string) => <QuickResponses query={new URLSearchParams({ ansicht: tab })} />;

beforeEach(() => {
  vi.spyOn(api, "quick").mockResolvedValue({ enabled: true, entries: [ENTRY], builtin: BUILTIN });
  vi.spyOn(api, "scenes").mockResolvedValue([]);
  vi.spyOn(api, "scripts").mockResolvedValue({ scripts: [SCRIPT], sandbox: true });
});
afterEach(() => {
  vi.restoreAllMocks();
  toast.mockReset();
});

describe("Quick-Response", () => {
  it("legt einen Eintrag mit Skript und Gerät an", async () => {
    const create = vi.spyOn(api, "createQuick").mockResolvedValue(ENTRY);
    show(page("eigene"));
    fireEvent.click(await screen.findByRole("button", { name: "Neue Quick-Response" }));
    fireEvent.change(screen.getByLabelText(/^Wenn du sagst/), { target: { value: "Wirf {zahl} Würfel\n" } });
    fireEvent.change(screen.getByLabelText(/^Antwortet Cat/), { target: { value: "Es ist {ergebnis}.\nGewürfelt: {ergebnis}" } });
    const add = screen.getByLabelText("Schritt hinzufügen");
    fireEvent.change(add, { target: { value: "script" } });
    await screen.findByRole("option", { name: "Würfel" });
    fireEvent.change(screen.getByLabelText("Skript"), { target: { value: "s1" } });
    fireEvent.change(screen.getByLabelText("seiten"), { target: { value: "{zahl}" } });
    fireEvent.change(add, { target: { value: "set" } });
    expect(screen.queryByRole("option", { name: "Temperatur" })).toBeNull(); // nicht schaltbar
    fireEvent.change(screen.getByLabelText("Gerät"), { target: { value: "rollo" } });
    expect(screen.getByLabelText("Befehl")).toHaveValue("up"); // passend zum Rollladen
    fireEvent.submit(screen.getByRole("dialog"));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith({
        name: "",
        phrases: ["Wirf {zahl} Würfel"],
        replies: ["Es ist {ergebnis}.", "Gewürfelt: {ergebnis}"],
        creative: false,
        steps: [
          { do: "script", script: "s1", args: { seiten: "{zahl}" }, into: "ergebnis" },
          { do: "set", device: "rollo", command: "up" },
        ],
      }),
    );
  });

  it("zeigt Fehler im Fenster und fragt vor dem Verwerfen", async () => {
    vi.spyOn(api, "saveQuick").mockRejectedValue(new ApiError("Diesen Satz gibt es schon.", 409));
    show(page("eigene"));
    fireEvent.click(await screen.findByRole("button", { name: "Filmabend bearbeiten" }));
    fireEvent.change(screen.getByLabelText(/^Wenn du sagst/), { target: { value: "Kinoabend" } });
    fireEvent.submit(screen.getByRole("dialog"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Diesen Satz gibt es schon.");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.getByRole("dialog")).toHaveTextContent("Änderungen verwerfen?");
    fireEvent.click(screen.getByRole("button", { name: "Verwerfen" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("sagt, welche Stufe einen Satz beantwortet", async () => {
    vi.spyOn(api, "testQuick").mockResolvedValue({ stage: "ki", by: "Die KI", detail: "" });
    show(page("eigene"));
    fireEvent.change(await screen.findByLabelText("Satz"), { target: { value: "Wer war Goethe" } });
    fireEvent.click(screen.getByRole("button", { name: "Wer antwortet?" }));
    expect(await screen.findByText("Nachdenken:")).toBeInTheDocument();
  });

  it("schaltet eingebaute Bereiche um, feste nicht", async () => {
    const save = vi.spyOn(api, "saveBuiltin").mockResolvedValue(BUILTIN);
    show(page("eingebaut"));
    fireEvent.click(await screen.findByRole("switch", { name: "Geräte schalten" }));
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith({ off: ["wetter", "geraete"], creative: true, replies: {} }),
    );
    expect(screen.queryByRole("switch", { name: "Timer und Wecker" })).toBeNull();
  });

  it("speichert einen Vorschlag von Claude erst nach dem Übernehmen", async () => {
    const proposal = {
      status: "open" as const,
      entries: [{ name: "Gute Nacht", phrases: ["Gute Nacht"], replies: ["Schlaf gut."], does: [], trial: "Schlaf gut." }],
      scripts: [],
      delete: [],
    };
    const answered: QuickChat = {
      ...CHAT,
      messages: [
        { id: "1", role: "user", text: "Bau Gute Nacht", proposal: null },
        { id: "2", role: "claude", text: "Fertig zum Ansehen.", proposal },
      ],
    };
    vi.spyOn(api, "quickChat").mockResolvedValue(CHAT);
    const send = vi.spyOn(api, "sendQuickChat").mockResolvedValue(answered);
    const decide = vi.spyOn(api, "decideQuickChat").mockResolvedValue(CHAT);
    show(page("claude"));
    fireEvent.change(await screen.findByLabelText("Nachricht an Claude"), { target: { value: "Bau Gute Nacht" } });
    fireEvent.click(screen.getByRole("button", { name: "Senden" }));
    const box = await screen.findByRole("region", { name: "Vorschlag" });
    expect(send).toHaveBeenCalledWith("Bau Gute Nacht");
    expect(decide).not.toHaveBeenCalled();
    fireEvent.click(within(box).getByRole("button", { name: "Übernehmen" }));
    await waitFor(() => expect(decide).toHaveBeenCalledWith("2", "accept"));
  });
});

describe("Python-Skripte", () => {
  it("liest Übergabewerte beim Tippen und probiert das Skript aus", async () => {
    vi.spyOn(api, "scriptParams").mockResolvedValue({ params: SCRIPT.params, error: null });
    const run = vi
      .spyOn(api, "runScript")
      .mockResolvedValue({ ok: true, text: "20", fields: {}, printed: "", duration_ms: 90 });
    show(<Scripts />);
    fireEvent.click(await screen.findByRole("button", { name: "Würfel bearbeiten" }));
    fireEvent.change(screen.getByLabelText("seiten (Zahl)"), { target: { value: "20" } });
    fireEvent.click(screen.getByRole("button", { name: "Skript starten" }));
    expect(await screen.findByText("Ergebnis nach 90 ms")).toBeInTheDocument();
    expect(run).toHaveBeenCalledWith(SCRIPT.code, { seiten: "20" });
  });
});

describe("Skill-Editor", () => {
  it("behält verschachtelte Schritte und ergänzt einen Auslöser", async () => {
    const save = vi.spyOn(api, "saveSkill").mockResolvedValue({} as SkillRow);
    const edit = {
      name: "Morgen",
      phrases: [],
      triggers: [],
      steps: [
        { do: "get" as const, device: "temp", into: "wert" },
        {
          do: "if" as const, left: "{wert}", op: "<" as const, right: "18",
          then: [{ do: "say" as const, text: "Kalt" }], else: [],
        },
      ],
    };
    show(<SkillEditor skill={{ id: "k", name: "Morgen", edit } as unknown as SkillRow} onClose={vi.fn()} onSaved={vi.fn()} />);
    fireEvent.submit(screen.getByRole("dialog"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Auslöser");
    fireEvent.click(screen.getByRole("button", { name: "Uhrzeit" }));
    fireEvent.click(screen.getByLabelText("Mo"));
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "Zieh dich warm an" } });
    fireEvent.submit(screen.getByRole("dialog"));
    await waitFor(() => expect(save).toHaveBeenCalled());
    const body = save.mock.calls[0]?.[1];
    expect(body?.triggers).toEqual([{ kind: "time", at: "07:00", days: ["mo"] }]);
    expect(body?.steps[1]).toMatchObject({ do: "if", then: [{ do: "say", text: "Zieh dich warm an" }] });
  });
});
