import { mdiCheck, mdiClose, mdiSend } from "@mdi/js";
import { useEffect, useRef, useState } from "react";
import { type QuickChat, type QuickProposal, api } from "../api";
import { message, useAdmin } from "../data";
import { Button, Card, Loading, Notice } from "../ui";
import { useLoad } from "../useLoad";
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
  const { connected, toast } = useAdmin();
  const { data, error, reload, setData } = useLoad(api.quickChat, [connected]);
  const [text, setText] = useState("");
  const [pending, setPending] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const busy = data?.busy ?? false;
  const length = data?.messages.length ?? 0;

  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(() => void reload(), 1500);
    return () => clearInterval(timer);
  }, [busy, reload]);

  useEffect(() => {
    if (length > 0) end.current?.scrollIntoView?.({ block: "nearest" });
  }, [length, busy]);

  const act = async (action: () => Promise<QuickChat>): Promise<boolean> => {
    setPending(true);
    try {
      setData(await action());
      return true;
    } catch (e) {
      toast(message(e), "error");
      return false;
    } finally {
      setPending(false);
    }
  };

  const send = async () => {
    const said = text.trim();
    if (!said || busy || pending) return;
    if (await act(() => api.sendQuickChat(said))) setText("");
  };

  if (!data) return error ? <Notice>{error}</Notice> : <Loading />;
  return (
    <Card
      title="Mit Claude bauen"
      action={
        length > 0 && (
          <Button disabled={pending} onClick={() => void act(api.clearQuickChat)}>
            Neues Gespräch
          </Button>
        )
      }
    >
      <div className="grid gap-3" aria-live="polite">
        {length === 0 && (
          <>
            <p className="max-w-[65ch]">
              Beschreib, was Cat auf welchen Satz tun oder sagen soll. Claude baut es, probiert es ohne echtes Schalten
              aus und zeigt es dir. Gespeichert wird erst, wenn du es übernimmst.
            </p>
            <ul className="grid justify-items-start gap-2">
              {IDEAS.map((idea) => (
                <li key={idea}>
                  <button type="button" className="adm-chip text-left hover:border-[var(--adm-accent)]" onClick={() => setText(idea)}>
                    {idea}
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
        {data.messages.map((m) =>
          m.role === "error" ? (
            <Notice key={m.id}>{m.text}</Notice>
          ) : (
            <div key={m.id} className="grid gap-2">
              <p className={`adm-say adm-say-${m.role}`}>{m.text}</p>
              {m.proposal && (
                <Proposal
                  proposal={m.proposal}
                  busy={pending || busy}
                  onDecide={(verdict) =>
                    void act(() => api.decideQuickChat(m.id, verdict)).then((done) => {
                      if (done && verdict === "accept") {
                        toast("Gespeichert, gilt ab sofort.");
                        onChanged();
                      }
                    })
                  }
                />
              )}
            </div>
          ),
        )}
        {busy && (
          <p role="status" className="text-sm text-[var(--adm-muted)]">
            Claude baut und probiert aus. Das kann eine Minute dauern …
          </p>
        )}
        <div ref={end} />
      </div>
      {data.blocked && (
        <div className="mt-3">
          <Notice tone="info">{data.blocked}</Notice>
        </div>
      )}
      <form
        className="mt-4 grid gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        <textarea
          aria-label="Nachricht an Claude"
          className="adm-input adm-area"
          rows={3}
          maxLength={4000}
          placeholder="Wenn ich … sage, dann soll Cat …"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send();
            }
          }}
        />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-sm text-[var(--adm-muted)]">
            {data.limit > 0 && `Heute ${data.used} von ${data.limit} Claude-Fragen benutzt. Jede Nachricht zählt als eine.`}
          </span>
          <Button tone="primary" type="submit" icon={mdiSend} disabled={!text.trim() || busy || pending || !!data.blocked}>
            Senden
          </Button>
        </div>
      </form>
    </Card>
  );
}
