import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { type SkillRow, api } from "./api";
import { AdminContext, type AdminData } from "./data";
import Skills from "./pages/Skills";

const SKILL: SkillRow = {
  id: "abc",
  name: "Filmabend",
  phrases: ["Filmabend"],
  starts: "wenn du „Filmabend“ sagst",
  steps: ["'Flurlicht' ausschalten", "„Viel Spaß“ sagen"],
  code: [],
  wish: "Filmabend",
  origin: "local",
  status: "active",
  running: false,
  edit: { name: "Filmabend", phrases: ["Filmabend"], triggers: [], steps: [{ do: "say", text: "Viel Spaß" }] },
  needs_value: false,
  runs: 0,
  last_run: null,
  last_error: "",
};

function show(rows: SkillRow[]) {
  const toast = vi.fn();
  vi.spyOn(api, "skills").mockResolvedValue(rows);
  render(
    <AdminContext.Provider value={{ connected: true, toast } as unknown as AdminData}>
      <Skills />
    </AdminContext.Provider>,
  );
  return toast;
}

afterEach(() => vi.restoreAllMocks());

describe("Skills", () => {
  it("zeigt den Ablauf, startet ihn und löscht erst nach Rückfrage", async () => {
    const run = vi.spyOn(api, "runSkill").mockResolvedValue({ message: "Viel Spaß" });
    const del = vi.spyOn(api, "deleteSkill").mockResolvedValue({});
    const toast = show([SKILL]);
    expect(await screen.findByText("„Viel Spaß“ sagen")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Filmabend starten" }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Viel Spaß"));
    expect(run).toHaveBeenCalledWith("abc");
    fireEvent.click(screen.getByRole("button", { name: "Filmabend löschen" }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Löschen" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("abc"));
  });

  it("bietet bei offenen Wünschen und Skills mit Angabe keinen Start an", async () => {
    show([
      { ...SKILL, status: "wish", steps: [], wish: "Würfle für mich" },
      { ...SKILL, id: "b", name: "Trinkgeld", needs_value: true },
    ]);
    expect(await screen.findByText(/Noch nicht gebaut/)).toHaveTextContent("Würfle für mich");
    expect(screen.queryByRole("button", { name: /starten$/ })).toBeNull();
  });
});
