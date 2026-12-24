import { mdiRefresh } from "@mdi/js";
import { type KeyboardEvent, type MouseEvent, useCallback, useEffect, useRef, useState } from "react";
import { LOGIN_PICTURE, type LoginInput, musicApi } from "../../lib/music";
import { message } from "../data";
import { Button, Labeled, Loading, Notice } from "../ui";

const PICTURE_MS = 700;
const STATUS_MS = 3000;
const KEYS = ["Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"];

/**
 * Bild des Browsers auf dem Server, Klicks und Tasten gehen dorthin zurück. So meldet sich der
 * Nutzer auf Apples eigener Seite an, samt Code. Nichts davon wird gespeichert oder protokolliert.
 */
export default function AppleLogin({ onDone }: { onDone: (signedIn: boolean) => void }) {
  const [picture, setPicture] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [visible, setVisible] = useState(false);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const done = useRef(onDone);
  done.current = onDone;

  useEffect(() => {
    let stopped = false;
    let url: string | null = null;
    const timers = new Set<ReturnType<typeof setTimeout>>();
    const later = (action: () => Promise<void>, ms: number) => {
      if (stopped) return;
      const timer = setTimeout(() => {
        timers.delete(timer);
        void action();
      }, ms);
      timers.add(timer);
    };
    const load = async () => {
      try {
        const resp = await fetch(LOGIN_PICTURE, { credentials: "same-origin", cache: "no-store" });
        if (resp.ok) {
          const next = URL.createObjectURL(await resp.blob());
          if (stopped) URL.revokeObjectURL(next);
          else {
            if (url) URL.revokeObjectURL(url);
            url = next;
            setPicture(next);
          }
        }
      } catch {
        // Kurz nicht erreichbar, das nächste Bild kommt gleich.
      }
      later(load, PICTURE_MS);
    };
    const check = async () => {
      try {
        const { status } = await musicApi.overview();
        if (!stopped && status.signed_in) return done.current(true);
      } catch {
        // wie oben
      }
      later(check, STATUS_MS);
    };
    const open = async () => {
      try {
        const { signed_in } = await musicApi.loginOpen();
        if (stopped) return;
        if (signed_in) return done.current(true);
        void load();
        later(check, STATUS_MS);
      } catch (e) {
        if (!stopped) setError(message(e));
      }
    };
    void open();
    return () => {
      stopped = true;
      timers.forEach(clearTimeout);
      if (url) URL.revokeObjectURL(url);
      void musicApi.loginClose().catch(() => undefined);
    };
  }, []);

  // Eine Eingabe nach der anderen, sonst kommen Buchstaben vertauscht an.
  const send = useCallback((input: LoginInput) => {
    queue.current = queue.current
      .then(() => musicApi.loginInput(input))
      .then(() => setError(null))
      .catch((e: unknown) => setError(message(e)));
  }, []);

  const click = (e: MouseEvent<HTMLElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    // Ohne Maus (Leertaste auf dem fokussierten Bild) gibt es keine Stelle zum Klicken.
    if (e.detail === 0 || !box.width || !box.height) return;
    const part = (v: number) => Math.min(1, Math.max(0, v));
    send({ type: "click", x: part((e.clientX - box.left) / box.width), y: part((e.clientY - box.top) / box.height) });
  };

  const key = (e: KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || (e.altKey && e.key.length > 1)) return;
    // Umschalt+Tab bleibt der Weg aus dem Bild heraus.
    if (e.key === "Tab" && e.shiftKey) return;
    if (e.key.length === 1) send({ type: "text", text: e.key });
    else if (KEYS.includes(e.key)) send({ type: "key", key: e.key });
    else return;
    e.preventDefault();
    // Esc soll in Apples Fenster wirken und nichts in der Verwaltung schließen.
    e.stopPropagation();
  };

  const submit = () => {
    if (!text) return;
    send({ type: "text", text });
    setText("");
  };

  return (
    <div className="grid gap-4">
      <p className="max-w-[65ch] text-sm text-[var(--adm-muted)]">
        Das ist Apples eigene Seite im Browser auf deinem Server. Tippe im Bild auf „Anmelden“ und dann in das Feld, das
        du ausfüllen willst. Der Code von Apple kommt danach auf eines deiner Geräte. Cat speichert weder Passwort noch
        Code.
      </p>
      {error && <Notice>{error}</Notice>}
      {!picture && !error && <Loading />}
      {picture && (
        <button
          type="button"
          onClick={click}
          onKeyDown={key}
          aria-label="Apples Anmeldeseite, Klicks und Tasten gehen dorthin"
          className="block w-full max-w-[62rem] cursor-pointer overflow-hidden rounded-lg border border-[var(--adm-line)] focus:outline-2 focus:outline-[var(--adm-accent)]"
        >
          <img src={picture} alt="" draggable={false} className="block w-full" />
        </button>
      )}
      {picture && (
        <>
          <form
            autoComplete="off"
            onSubmit={(e) => {
              e.preventDefault();
              submit();
            }}
            className="grid max-w-[36rem] gap-2"
          >
            <Labeled label="Text eintippen" hint="Er landet in dem Feld, das du im Bild angetippt hast.">
              <input
                className="adm-input"
                type={visible ? "text" : "password"}
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                maxLength={500}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
            </Labeled>
            <div className="flex flex-wrap gap-2">
              <Button type="submit" tone="primary" disabled={!text}>
                Einfügen
              </Button>
              <Button onClick={() => setVisible(!visible)}>{visible ? "Text verbergen" : "Text zeigen"}</Button>
            </div>
          </form>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => send({ type: "key", key: "Enter" })}>Eingabetaste</Button>
            <Button onClick={() => send({ type: "key", key: "Tab" })}>Nächstes Feld</Button>
            <Button onClick={() => send({ type: "key", key: "Backspace" })}>Zeichen löschen</Button>
            <Button onClick={() => send({ type: "scroll", x: 0.5, y: 0.5, dy: -300 })}>Hoch</Button>
            <Button onClick={() => send({ type: "scroll", x: 0.5, y: 0.5, dy: 300 })}>Runter</Button>
            <Button icon={mdiRefresh} onClick={() => send({ type: "reload" })}>
              Seite neu laden
            </Button>
          </div>
        </>
      )}
      <div>
        <Button onClick={() => onDone(false)}>Anmeldung schließen</Button>
      </div>
    </div>
  );
}
