import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { type DoctorChat, type DoctorMessage, api } from "./api";
import { AdminContext, type AdminData } from "./data";
import Doctor from "./pages/Doctor";

const EMPTY: DoctorChat = { busy: false, activity: "", blocked: null, used: 1, limit: 30, messages: [] };
const ANSWER: DoctorMessage = {
  id: "2",
  role: "claude",
  text: "Cat kennt das Wort nicht.",
  looked: ["Status", "Log: rollo"],
  report: "",
  proposal: { status: "open", steps: ["Weitere Namen: Leselampe", "Cat neu starten"], results: [] },
};
const toast = vi.fn();
const reload = vi.fn();

function show(chat: DoctorChat) {
  vi.spyOn(api, "doctorChat").mockResolvedValue(chat);
  const admin = { connected: true, toast, reloadDevices: reload, reloadOverview: reload } as unknown as AdminData;
  render(
    <AdminContext.Provider value={admin}>
      <Doctor />
    </AdminContext.Provider>,
  );
}
afterEach(() => {
  vi.restoreAllMocks();
  toast.mockReset();
  reload.mockReset();
});

describe("Fehlerhilfe", () => {
  it("ändert erst nach dem Übernehmen und meldet einen Fehlschlag", async () => {
    const send = vi.spyOn(api, "sendDoctorChat").mockResolvedValue({ ...EMPTY, messages: [ANSWER] });
    const failed: DoctorMessage = {
      ...ANSWER,
      proposal: { ...ANSWER.proposal!, status: "accepted", results: [{ ok: false, text: "Platte voll" }] },
    };
    const decide = vi.spyOn(api, "decideDoctorChat").mockResolvedValue({ ...EMPTY, messages: [failed] });
    show(EMPTY);
    fireEvent.change(await screen.findByLabelText("Nachricht an Claude"), { target: { value: "Licht geht nicht" } });
    fireEvent.click(screen.getByRole("button", { name: "Senden" }));
    const box = await screen.findByRole("region", { name: "Reparatur" });
    expect(send).toHaveBeenCalledWith("Licht geht nicht");
    expect(screen.getByText("Angesehen: Status, Log: rollo")).toBeInTheDocument();
    expect(decide).not.toHaveBeenCalled();
    fireEvent.click(within(box).getByRole("button", { name: "Übernehmen" }));
    expect(await screen.findByText(/Fehlgeschlagen: Platte voll.*nicht mehr ausgeführt/)).toBeInTheDocument();
    expect(decide).toHaveBeenCalledWith("2", "accept");
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(2));
    expect(toast).not.toHaveBeenCalledWith("Übernommen.");
  });

  it("zeigt, was gerade passiert, und bietet den Bericht zum Kopieren an", async () => {
    show({
      ...EMPTY,
      busy: true,
      activity: "Claude sieht nach. Log",
      messages: [{ ...ANSWER, proposal: null, report: "Fehler in dialog.py" }],
    });
    expect(await screen.findByText("Claude sieht nach. Log …")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Bericht kopieren" }));
    await waitFor(() => expect(toast).toHaveBeenCalled()); // jsdom hat keine Zwischenablage
    expect(screen.getByText("Fehler in dialog.py")).toBeInTheDocument();
  });
});
