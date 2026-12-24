import { mdiCheck, mdiClose } from "@mdi/js";
import { type QuickProposal, api } from "../api";
import ClaudeChat from "../ClaudeChat";
import { useAdmin } from "../data";
import { Button } from "../ui";
import { EntryBody } from "./QuickResponses";

const IDEAS = [
  "Wenn ich „Gute Nacht“ sage, mach alle Lichter aus und wünsch mir was Nettes.",
  "Bau mir einen Trinkgeldrechner: Betrag sagen, zehn Prozent drauf, gerundet.",
  "Auf „Was koche ich heute“ soll Cat aus einer Liste von Gerichten eins auswählen.",
];

function Proposal({
  proposal,
  busy,
  onDecide,
}: {
  proposal: QuickProposal;
  busy: boolean;
  onDecide: (verdict: "accept" | "reject") => void;
}) {
  return (
    <section aria-label="Vorschlag" className="adm-card w-full max-w-[44rem]">
      <div className="grid gap-4 p-4">
        {proposal.entries.map((e) => (
          <div key={e.name}>
            <h3 className="mb-2 font-medium">{e.name}</h3>
            <EntryBody phrases={e.phrases} replies={e.replies} does={e.does} />
            {e.trial && (
              <p className="mt-2 text-sm text-[var(--adm-muted)] [overflow-wrap:anywhere]">Probelauf: {e.trial}</p>
            )}
          </div>
        ))}
        {proposal.scripts.map((s) => (
          <div key={s.name}>
            <h3 className="font-medium">Python-Skript „{s.name}“</h3>
            {s.description && <p className="text-sm text-[var(--adm-muted)]">{s.description}</p>}
            <details className="mt-2">
              <summary className="cursor-pointer text-sm">Code ansehen</summary>
              <pre className="adm-input adm-code mt-2">{s.code}</pre>
            </details>
            {s.trial && (
              <p className="mt-2 text-sm text-[var(--adm-muted)] [overflow-wrap:anywhere]">Probelauf: {s.trial}</p>
            )}
          </div>
        ))}
        {proposal.delete.length > 0 && <p>Gelöscht wird: {proposal.delete.map((d) => `„${d}“`).join(", ")}</p>}
        {proposal.status === "open" ? (
          <div className="flex flex-wrap gap-2">
            <Button tone="primary" icon={mdiCheck} disabled={busy} onClick={() => onDecide("accept")}>
              Übernehmen
            </Button>
            <Button icon={mdiClose} disabled={busy} onClick={() => onDecide("reject")}>
              Verwerfen
            </Button>
          </div>
        ) : (
          <p className="text-sm text-[var(--adm-muted)]">
            {proposal.status === "accepted" ? "Übernommen." : "Nicht übernommen."}
          </p>
        )}
      </div>
    </section>
  );
}

export default function QuickChatTab({ onChanged }: { onChanged: () => void }) {
  const { toast } = useAdmin();
  return (
    <ClaudeChat
      title="Mit Claude bauen"
      intro="Beschreib, was Cat auf welchen Satz tun oder sagen soll. Claude baut es, probiert es ohne echtes Schalten aus und zeigt es dir. Gespeichert wird erst, wenn du es übernimmst."
      ideas={IDEAS}
      placeholder="Wenn ich … sage, dann soll Cat …"
      load={api.quickChat}
      send={api.sendQuickChat}
      clear={api.clearQuickChat}
      working={() => "Claude baut und probiert aus. Das kann eine Minute dauern …"}
    >
      {(m, busy, act) =>
        m.proposal && (
          <Proposal
            proposal={m.proposal}
            busy={busy}
            onDecide={(verdict) =>
              void act(() => api.decideQuickChat(m.id, verdict)).then((chat) => {
                if (chat && verdict === "accept") {
                  toast("Gespeichert, gilt ab sofort.");
                  onChanged();
                }
              })
            }
          />
        )
      }
    </ClaudeChat>
  );
}
