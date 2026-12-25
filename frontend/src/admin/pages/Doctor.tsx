import { mdiCheck, mdiClose, mdiContentCopy } from "@mdi/js";
import { type DoctorMessage, api } from "../api";
import ClaudeChat from "../ClaudeChat";
import { useAdmin } from "../data";
import { Button, Notice, PageTitle } from "../ui";

const IDEAS = [
  "Cat hat gerade etwas nicht verstanden. Woran lag das?",
  "Ein Gerät lässt sich nicht schalten: ",
  "Der Echo antwortet nicht.",
  "Gibt es Fehler im Log, um die ich mich kümmern sollte?",
];

function Repair({
  repair,
  busy,
  onDecide,
}: {
  repair: NonNullable<DoctorMessage["proposal"]>;
  busy: boolean;
  onDecide: (verdict: "accept" | "reject") => void;
}) {
  const skipped = repair.steps.length - repair.results.length;
  return (
    <section aria-label="Reparatur" className="adm-card w-full max-w-[44rem]">
      <div className="grid gap-3 p-4">
        <h3 className="font-medium">Das würde Cat ändern</h3>
        <ol className="grid list-decimal gap-1 pl-5 [overflow-wrap:anywhere]">
          {repair.steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        {repair.status === "open" && (
          <div className="flex flex-wrap gap-2">
            <Button tone="primary" icon={mdiCheck} disabled={busy} onClick={() => onDecide("accept")}>
              Übernehmen
            </Button>
            <Button icon={mdiClose} disabled={busy} onClick={() => onDecide("reject")}>
              Verwerfen
            </Button>
          </div>
        )}
        {repair.status === "rejected" && <p className="text-sm text-[var(--adm-muted)]">Nicht übernommen.</p>}
        {repair.status === "accepted" &&
          (repair.results.every((r) => r.ok) ? (
            <p className="text-sm text-[var(--adm-ok)]">Erledigt.</p>
          ) : (
            <Notice>
              {repair.results.filter((r) => !r.ok).map((r) => `Fehlgeschlagen: ${r.text}`)}
              {skipped > 0 && " Die Schritte danach hat Cat nicht mehr ausgeführt."}
            </Notice>
          ))}
      </div>
    </section>
  );
}

function Report({ text }: { text: string }) {
  const { toast } = useAdmin();
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      toast("Bericht kopiert.");
    } catch {
      // Ohne HTTPS gibt der Browser die Zwischenablage nicht frei.
      toast("Kopieren geht hier nicht. Markiere den Text und kopiere ihn von Hand.", "error");
    }
  };
  return (
    <section aria-label="Fehlerbericht" className="adm-card w-full max-w-[44rem]">
      <div className="grid gap-3 p-4">
        <h3 className="font-medium">Bericht für die Entwicklung</h3>
        <p className="text-sm text-[var(--adm-muted)]">
          Das lässt sich hier nicht beheben. Gib den Bericht in dein Projekt bei Claude Code weiter.
        </p>
        <pre className="adm-input adm-code max-h-80 overflow-auto whitespace-pre-wrap">{text}</pre>
        <div>
          <Button icon={mdiContentCopy} onClick={() => void copy()}>
            Bericht kopieren
          </Button>
        </div>
      </div>
    </section>
  );
}

export default function Doctor() {
  const { toast, reloadDevices, reloadOverview } = useAdmin();
  const decide = (verdict: "accept" | "reject", result: DoctorMessage["proposal"]) => {
    if (verdict === "reject" || !result) return;
    if (result.results.every((r) => r.ok)) toast("Übernommen.");
    void reloadDevices();
    void reloadOverview();
  };
  return (
    <>
      <PageTitle
        title="Fehlerhilfe"
        intro="Claude sucht die Ursache in Log, Protokoll, Geräten und Einstellungen von Cat. Was es dafür liest, geht an Anthropic. Passwörter und Token entfernt Cat vorher."
      />
      <ClaudeChat
        title="Mit Claude Fehler beheben"
        intro="Beschreib, was nicht geht: was du gesagt oder getippt hast, wann das war und was stattdessen passiert ist. Geändert wird erst etwas, wenn du es übernimmst."
        ideas={IDEAS}
        placeholder="Was geht nicht?"
        load={api.doctorChat}
        send={api.sendDoctorChat}
        clear={api.clearDoctorChat}
        working={(chat) => `${chat.activity || "Claude denkt nach"} …`}
      >
        {(m, busy, act) => (
          <>
            {m.looked.length > 0 && (
              <p className="text-sm text-[var(--adm-muted)] [overflow-wrap:anywhere]">
                Angesehen: {m.looked.join(", ")}
              </p>
            )}
            {m.proposal && (
              <Repair
                repair={m.proposal}
                busy={busy}
                onDecide={(verdict) =>
                  void act(() => api.decideDoctorChat(m.id, verdict)).then((chat) =>
                    decide(verdict, chat?.messages.find((x) => x.id === m.id)?.proposal ?? null),
                  )
                }
              />
            )}
            {m.report && <Report text={m.report} />}
          </>
        )}
      </ClaudeChat>
    </>
  );
}
