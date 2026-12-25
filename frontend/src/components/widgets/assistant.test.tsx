import { act, fireEvent, render, screen } from "@testing-library/react";
import { countdown } from "../../lib/assistant";
import { startRinging } from "../../lib/ringtone";
import type { WidgetState } from "../../state/store";
import RingBanner from "../RingBanner";
import { renderWidget } from "./renderWidget";

vi.mock("../../lib/ringtone", () => ({ startRinging: vi.fn(() => () => {}) }));

const NOW = 1_800_000_000;
const widget = (kind: string, data: Record<string, unknown>): WidgetState => ({
  id: kind,
  kind,
  title: kind === "lists" ? "Listen" : "Timer und Wecker",
  status: "ok",
  data,
  error: null,
  updatedAt: 1,
  refreshable: false,
});
const entry = (over: Record<string, unknown>) => ({
  id: "a",
  kind: "timer",
  name: "Pizza-Timer",
  when: "",
  due: NOW + 90,
  left: null,
  total: 120,
  room: null,
  ...over,
});
const fetched = vi.fn(async (..._: unknown[]) => new Response("{}", { status: 200 }));

beforeEach(() => {
  vi.useFakeTimers({ now: NOW * 1000 + 5000 }); // Die Uhr des Browsers geht 5 s vor.
  vi.stubGlobal("fetch", fetched);
  fetched.mockClear();
  vi.mocked(startRinging).mockClear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("schreibt Restzeiten", () => {
  expect([countdown(65), countdown(3725), countdown(-3)]).toEqual(["1:05", "1:02:05", "0:00"]);
});

it("zählt nach der Uhr des Servers herunter und löscht Einträge", async () => {
  const entries = [entry({}), entry({ id: "b", kind: "alarm", name: "Wecker", when: "morgen um 7 Uhr" })];
  render(renderWidget(widget("timers", { entries, ringing: [], now: NOW }), () => {}));
  expect(screen.getByText("1:30")).toBeInTheDocument();
  act(() => vi.advanceTimersByTime(10_000));
  expect(screen.getByText("1:20")).toBeInTheDocument();
  expect(screen.getByText("morgen um 7 Uhr")).toBeInTheDocument();
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "Pizza-Timer löschen" })));
  expect(fetched).toHaveBeenCalledWith("/api/assistant/clock/a", expect.objectContaining({ method: "DELETE" }));
});

it("ein pausierter Timer steht still", () => {
  render(renderWidget(widget("timers", { entries: [entry({ due: null, left: 45 })], now: NOW }), () => {}));
  act(() => vi.advanceTimersByTime(10_000));
  expect(screen.getByText("0:45")).toBeInTheDocument();
  expect(screen.getByText("pausiert")).toBeInTheDocument();
});

it("hakt Listeneinträge ab, ergänzt sie und wechselt die Liste", async () => {
  const lists = [
    { name: "Einkaufsliste", items: ["Milch", "Brot"] },
    { name: "Urlaub", items: ["Zelt"] },
  ];
  render(renderWidget(widget("lists", { lists }), () => {}));
  await act(async () => fireEvent.click(screen.getByRole("checkbox", { name: "Milch" })));
  expect(fetched.mock.calls[0]).toEqual([
    "/api/assistant/lists/remove",
    expect.objectContaining({ body: JSON.stringify({ list: "Einkaufsliste", item: "Milch" }) }),
  ]);
  fireEvent.click(screen.getByRole("tab", { name: "Urlaub (1)" }));
  const field = screen.getByRole("textbox", { name: "Neuer Eintrag für Urlaub" });
  fireEvent.change(field, { target: { value: "Lampe" } });
  await act(async () => fireEvent.submit(field));
  expect(field).toHaveValue("");
  expect(fetched).toHaveBeenLastCalledWith(
    "/api/assistant/lists/add",
    expect.objectContaining({ body: JSON.stringify({ list: "Urlaub", item: "Lampe" }) }),
  );
});

it("zeigt einen Fehler statt ihn zu verschlucken", async () => {
  fetched.mockResolvedValueOnce(new Response("", { status: 500 }));
  render(renderWidget(widget("lists", { lists: [{ name: "Einkaufsliste", items: ["Milch"] }] }), () => {}));
  await act(async () => fireEvent.click(screen.getByRole("checkbox", { name: "Milch" })));
  expect(screen.getByRole("alert")).toHaveTextContent("Fehler 500");
});

describe("RingBanner", () => {
  const ringing = (browser: boolean) => widget("timers", { ringing: [{ id: "a", text: "Dein Timer ist abgelaufen.", browser }] });

  it("ist ohne Klingeln unsichtbar", () => {
    const { container } = render(<RingBanner widget={widget("timers", { ringing: [] })} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("klingelt im Browser nur, wenn kein Lautsprecher da ist, und stoppt", async () => {
    const { rerender } = render(<RingBanner widget={ringing(false)} />);
    expect(startRinging).not.toHaveBeenCalled();
    rerender(<RingBanner widget={ringing(true)} />);
    expect(startRinging).toHaveBeenCalledTimes(1);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Stopp" })));
    expect(fetched).toHaveBeenCalledWith("/api/assistant/silence", expect.objectContaining({ method: "POST" }));
  });
});
