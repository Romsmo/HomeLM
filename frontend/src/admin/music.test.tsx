import { act, createEvent, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { renderWidget } from "../components/widgets/renderWidget";
import { type Amp, type MusicOverview, musicApi } from "../lib/music";
import type { WidgetState } from "../state/store";
import { AdminContext, type AdminData } from "./data";
import AppleLogin from "./pages/AppleLogin";
import Music from "./pages/Music";

const YAMAHA: Amp = {
  id: "yamaha",
  name: "Yamaha",
  host: "192.168.1.31",
  room: "Wohnzimmer",
  mode: "auto",
  start_volume: 25,
  max_volume: 60,
};
const DATA: MusicOverview = {
  enabled: true,
  reachable: true,
  status: { signed_in: null, playing: false, volume: null },
  place: "",
  error: null,
  config: { amps: [YAMAHA], default: "echo", rooms: {} },
  echo_rooms: ["Wohnzimmer", "Küche"],
  secure: true,
};

function show(over: Partial<MusicOverview> = {}) {
  const toast = vi.fn();
  vi.spyOn(musicApi, "overview").mockResolvedValue({ ...DATA, ...over });
  const save = vi.spyOn(musicApi, "saveConfig").mockImplementation(async (c) => c);
  render(
    <AdminContext.Provider value={{ connected: true, toast, rooms: ["Wohnzimmer"] } as unknown as AdminData}>
      <Music />
    </AdminContext.Provider>,
  );
  return { toast, save };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Seite Musik", () => {
  it("macht die Anlage zum Standard, der Echo spricht dann nur noch", async () => {
    const { save } = show();
    fireEvent.click(await screen.findByRole("radio", { name: /Auf der Anlage „Yamaha“.*nur zum Sprechen/ }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ ...DATA.config, default: "yamaha" }));
    fireEvent.change(screen.getByLabelText(/Echo in: Küche/), { target: { value: "yamaha" } });
    await waitFor(() => expect(save).toHaveBeenLastCalledWith({ ...DATA.config, rooms: { Küche: "yamaha" } }));
  });

  it("räumt beim Entfernen einer Anlage Standard und Ausnahmen mit auf", async () => {
    const { save } = show({ config: { amps: [YAMAHA], default: "yamaha", rooms: { Küche: "yamaha", Bad: "echo" } } });
    fireEvent.click(await screen.findByRole("button", { name: "Yamaha entfernen" }));
    expect(save).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Entfernen" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ amps: [], default: "echo", rooms: { Bad: "echo" } }));
  });

  it("zeigt den Fehler beim Anlegen im Fenster und lässt es offen", async () => {
    const { save } = show();
    save.mockRejectedValue(new Error("Yamaha: Das ist keine Adresse im Heimnetz"));
    fireEvent.click(await screen.findByRole("button", { name: "Hinzufügen" }));
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Bad" } });
    fireEvent.change(screen.getByLabelText(/^Adresse/), { target: { value: "x y" } });
    fireEvent.submit(screen.getByRole("dialog"));
    expect(await screen.findByText(/keine Adresse/)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("öffnet die Anmeldung nur über https", async () => {
    show({ secure: false });
    expect(await screen.findByRole("button", { name: "Anmeldung öffnen" })).toBeDisabled();
    expect(screen.getByText(/nur über die sichere Adresse/)).toBeInTheDocument();
  });

  it("erklärt, was fehlt, wenn Musik nicht eingerichtet ist", async () => {
    show({ enabled: false });
    expect(await screen.findByText(/CAT_MUSIC_URL/)).toBeInTheDocument();
    expect(screen.queryByText("Wo Musik läuft")).toBeNull();
  });
});

describe("Anmeldung bei Apple", () => {
  const start = async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, blob: async () => new Blob(["bild"]) })));
    Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => {} });
    vi.spyOn(musicApi, "loginOpen").mockResolvedValue({ signed_in: false });
    const input = vi.spyOn(musicApi, "loginInput").mockResolvedValue({});
    const close = vi.spyOn(musicApi, "loginClose").mockResolvedValue({});
    const done = vi.fn();
    const view = render(<AppleLogin onDone={done} />);
    return { input, close, done, view, picture: await screen.findByRole("button", { name: /Anmeldeseite/ }) };
  };

  it("schickt Klicks als Anteil des Bildes und Tasten der Reihe nach", async () => {
    const { input, picture } = await start();
    picture.getBoundingClientRect = () => ({ left: 100, top: 50, width: 500, height: 360 }) as DOMRect;
    fireEvent.click(picture, { clientX: 350, clientY: 140, detail: 1 });
    fireEvent.keyDown(picture, { key: "a" });
    fireEvent.keyDown(picture, { key: "Enter" });
    await waitFor(() => expect(input).toHaveBeenCalledTimes(3));
    expect(input.mock.calls.map(([i]) => i)).toEqual([
      { type: "click", x: 0.5, y: 0.25 },
      { type: "text", text: "a" },
      { type: "key", key: "Enter" },
    ]);
    const leave = createEvent.keyDown(picture, { key: "Tab", shiftKey: true });
    fireEvent(picture, leave);
    expect(leave.defaultPrevented).toBe(false);
  });

  it("verdeckt eingetippten Text, leert das Feld und schließt den Browser am Ende", async () => {
    const { input, close, view } = await start();
    const field = screen.getByLabelText(/^Text eintippen/);
    expect(field).toHaveAttribute("type", "password");
    fireEvent.change(field, { target: { value: "geheim" } });
    fireEvent.click(screen.getByRole("button", { name: "Einfügen" }));
    expect(field).toHaveValue("");
    await waitFor(() => expect(input).toHaveBeenCalledWith({ type: "text", text: "geheim" }));
    view.unmount();
    expect(close).toHaveBeenCalled();
  });
});

describe("Musikkarte", () => {
  const widget = (data: Record<string, unknown>): WidgetState => ({
    id: "music",
    kind: "music",
    title: "Musik",
    status: "ok",
    data,
    error: null,
    updatedAt: 1,
    refreshable: false,
  });

  it("zeigt Titel und Ort, hält an und stellt die Lautstärke", async () => {
    const control = vi.spyOn(musicApi, "control").mockResolvedValue({});
    const volume = vi.spyOn(musicApi, "volume").mockResolvedValue({});
    render(renderWidget(widget({ title: "Innuendo", artist: "Queen", playing: true, place: "Yamaha", volume: 30 }), () => {}));
    expect(screen.getByText("läuft: Yamaha")).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Pause" })));
    expect(control).toHaveBeenCalledWith("pause");
    const slider = screen.getByRole("slider", { name: "Lautstärke" });
    fireEvent.change(slider, { target: { value: "42" } });
    expect(volume).not.toHaveBeenCalled();
    await act(async () => fireEvent.pointerUp(slider));
    expect(volume).toHaveBeenCalledWith(42);
  });
});
