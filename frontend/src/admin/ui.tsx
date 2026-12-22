import { mdiAlertCircleOutline, mdiClose, mdiMagnify } from "@mdi/js";
import { type ReactNode, useEffect, useId, useRef } from "react";

export function Icon({ path, size = 22 }: { path: string; size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="currentColor" aria-hidden className="shrink-0">
      <path d={path} />
    </svg>
  );
}

export function Button({
  children,
  onClick,
  tone = "plain",
  type = "button",
  disabled,
  icon,
  label,
}: {
  children?: ReactNode;
  onClick?: () => void;
  tone?: "plain" | "primary" | "danger";
  type?: "button" | "submit";
  disabled?: boolean;
  icon?: string;
  /** Nur nötig, wenn der Knopf bloß ein Symbol zeigt oder mehr Zusammenhang braucht. */
  label?: string;
}) {
  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={children ? undefined : label}
      className={`adm-btn adm-btn-${tone} ${children ? "" : "adm-btn-icon"}`}
    >
      {icon && <Icon path={icon} size={18} />}
      {children}
    </button>
  );
}

export function Switch({
  on,
  onChange,
  label,
  disabled,
}: {
  on: boolean;
  onChange: (on: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!on)}
      className="adm-switch"
    >
      <span />
    </button>
  );
}

export function PageTitle({ title, intro, children }: { title: string; intro?: string; children?: ReactNode }) {
  return (
    <header className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold text-balance">{title}</h1>
        {intro && <p className="mt-1 max-w-[65ch] text-sm text-[var(--adm-muted)]">{intro}</p>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </header>
  );
}

export function Card({
  title,
  action,
  children,
  flush,
}: {
  title?: string;
  action?: ReactNode;
  children: ReactNode;
  /** Ohne Innenabstand, für Listen und Tabellen bis an den Rand. */
  flush?: boolean;
}) {
  return (
    <section aria-label={title} className="adm-card">
      {title && (
        <div className="flex min-h-12 items-center justify-between gap-3 px-4 pt-3">
          <h2 className="font-medium">{title}</h2>
          {action}
        </div>
      )}
      <div className={flush ? "pt-1" : "p-4"}>{children}</div>
    </section>
  );
}

export function Row({
  icon,
  title,
  sub,
  children,
}: {
  icon?: ReactNode;
  title: ReactNode;
  sub?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <li className="adm-row">
      {icon}
      <div className="min-w-0 flex-1">
        <div className="[overflow-wrap:anywhere]">{title}</div>
        {sub && <div className="text-sm text-[var(--adm-muted)] [overflow-wrap:anywhere]">{sub}</div>}
      </div>
      {children && <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">{children}</div>}
    </li>
  );
}

export function Notice({ tone = "error", children }: { tone?: "error" | "info"; children: ReactNode }) {
  return (
    <div role={tone === "error" ? "alert" : "status"} className={`adm-notice adm-notice-${tone}`}>
      <Icon path={mdiAlertCircleOutline} size={20} />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="px-4 py-8 text-center text-sm text-[var(--adm-muted)]">{children}</p>;
}

export function Loading() {
  return (
    <p role="status" className="py-8 text-center text-sm text-[var(--adm-muted)]">
      Lädt …
    </p>
  );
}

export function Search({ value, onChange, label }: { value: string; onChange: (v: string) => void; label: string }) {
  return (
    <label className="adm-search">
      <Icon path={mdiMagnify} size={20} />
      <input
        type="search"
        aria-label={label}
        placeholder={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

export function Labeled({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="block">
      <span className="text-sm font-medium">{label}</span>
      <div className="mt-1">{children}</div>
      {hint && <span className="mt-1 block text-sm text-[var(--adm-muted)]">{hint}</span>}
    </label>
  );
}

/** Eingabe für einen Raum mit Vorschlägen; ein neuer Name legt einen neuen Raum an. */
export function RoomInput({ value, onChange, rooms }: { value: string; onChange: (v: string) => void; rooms: string[] }) {
  const id = useId();
  return (
    <>
      <input
        className="adm-input"
        list={id}
        required
        maxLength={60}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <datalist id={id}>
        {rooms.map((r) => (
          <option key={r} value={r} />
        ))}
      </datalist>
    </>
  );
}

export function Toggle({
  label,
  hint,
  on,
  onChange,
  disabled,
}: {
  label: string;
  hint?: string;
  on: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div>
        <div className="text-sm font-medium">{label}</div>
        {hint && <div className="text-sm text-[var(--adm-muted)]">{hint}</div>}
      </div>
      <Switch on={on} onChange={onChange} label={label} disabled={disabled} />
    </div>
  );
}

const FOCUSABLE = "input, select, textarea, button, a[href]";

export function Dialog({
  title,
  onClose,
  children,
  footer,
  onSubmit,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  onSubmit?: () => void;
}) {
  const box = useRef<HTMLFormElement>(null);
  const titleId = useId();
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const items = () => [...(box.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])];
    // Das erste Element ist der Schließen-Knopf im Kopf, der Fokus gehört auf den Inhalt.
    (items()[1] ?? items()[0])?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeRef.current();
      if (e.key !== "Tab") return;
      const all = items().filter((el) => !el.hasAttribute("disabled"));
      const first = all[0];
      const last = all[all.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last?.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      before?.focus?.();
    };
  }, []);

  return (
    <div className="adm-overlay">
      <form
        ref={box}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="adm-dialog"
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit?.();
        }}
      >
        <div className="flex items-center justify-between gap-3 px-5 pt-4">
          <h2 id={titleId} className="text-lg font-semibold">
            {title}
          </h2>
          <Button icon={mdiClose} label="Schließen" onClick={onClose} />
        </div>
        <div className="grid min-h-0 gap-4 overflow-y-auto px-5 py-4">{children}</div>
        {footer && <div className="flex flex-wrap justify-end gap-2 px-5 pb-5">{footer}</div>}
      </form>
    </div>
  );
}
