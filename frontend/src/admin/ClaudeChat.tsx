import { mdiSend } from "@mdi/js";
import { type ReactNode, useEffect, useRef, useState } from "react";
import type { ChatBase, ChatMessage } from "./api";
import { message, useAdmin } from "./data";
import { Button, Card, Loading, Notice } from "./ui";
import { useLoad } from "./useLoad";

/** Gemeinsame Oberfläche der Chats mit Claude: Quick-Responses bauen und Fehler beheben. */
export default function ClaudeChat<C extends ChatBase<ChatMessage>>({
  title,
  intro,
  ideas,
  placeholder,
  load,
  send,
  clear,
  working,
  children,
}: {
  title: string;
  intro: string;
  ideas: string[];
  placeholder: string;
  load: () => Promise<C>;
  send: (text: string) => Promise<C>;
  clear: () => Promise<C>;
  /** Was unter dem Verlauf steht, solange Claude arbeitet. */
  working: (chat: C) => string;
  /** Was unter einer Antwort steht. `act` führt eine Aktion aus und liefert den neuen Stand, bei Fehlern null. */
  children: (message: C["messages"][number], busy: boolean, act: (action: () => Promise<C>) => Promise<C | null>) => ReactNode;
}) {
  const { connected, toast } = useAdmin();
  const { data, error, reload, setData } = useLoad(load, [connected]);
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

  const act = async (action: () => Promise<C>): Promise<C | null> => {
    setPending(true);
    try {
      const next = await action();
      setData(next);
      return next;
    } catch (e) {
      toast(message(e), "error");
      return null;
    } finally {
      setPending(false);
    }
  };

  const submit = async () => {
    const said = text.trim();
    if (!said || busy || pending) return;
    if (await act(() => send(said))) setText("");
  };

  if (!data) return error ? <Notice>{error}</Notice> : <Loading />;
  return (
    <Card
      title={title}
      action={
        length > 0 && (
          <Button disabled={pending} onClick={() => void act(clear)}>
            Neues Gespräch
          </Button>
        )
      }
    >
      <div className="grid gap-3" aria-live="polite">
        {length === 0 && (
          <>
            <p className="max-w-[65ch]">{intro}</p>
            <ul className="grid justify-items-start gap-2">
              {ideas.map((idea) => (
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
              {children(m, pending || busy, act)}
            </div>
          ),
        )}
        {busy && (
          <p role="status" className="text-sm text-[var(--adm-muted)]">
            {working(data)}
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
          void submit();
        }}
      >
        <textarea
          aria-label="Nachricht an Claude"
          className="adm-input adm-area"
          rows={3}
          maxLength={4000}
          placeholder={placeholder}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void submit();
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
