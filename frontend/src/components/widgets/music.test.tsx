import { act, fireEvent, render, screen } from "@testing-library/react";
import { musicApi } from "../../lib/music";
import type { WidgetState } from "../../state/store";
import { renderWidget } from "./renderWidget";

afterEach(() => vi.restoreAllMocks());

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

  it("sucht, zeigt eigene Playlists und spielt einen Treffer", async () => {
    const hit = { kind: "songs", id: "1", title: "Innuendo", artist: "Queen" } as const;
    const mine = { kind: "playlists", id: "p.1", title: "Sport", artist: "" } as const;
    const search = vi.spyOn(musicApi, "search").mockResolvedValue([hit]);
    vi.spyOn(musicApi, "playlists").mockResolvedValue([mine]);
    const play = vi.spyOn(musicApi, "play").mockResolvedValue({});
    render(renderWidget(widget({}), () => {}));
    fireEvent.change(screen.getByRole("searchbox", { name: "Musik suchen" }), { target: { value: " Queen " } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Suchen" })));
    expect(search).toHaveBeenCalledWith("Queen");
    expect(screen.getByText("Titel, Queen")).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Meine Playlists" })));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Sport abspielen" })));
    expect(play).toHaveBeenCalledWith(mine);
  });
});
