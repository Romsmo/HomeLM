import { mdiRestore } from "@mdi/js";
import { useMemo, useState } from "react";
import { ApiError, type SettingField, type SettingValue, api } from "../api";
import { message, useAdmin } from "../data";
import { count, parseNumber, showNumber } from "../format";
import { Button, Card, Dialog, Labeled, Loading, Notice, PageTitle, Switch } from "../ui";
import { useLoad } from "../useLoad";

/** Eingaben sind Text, damit "2," beim Tippen stehen bleibt. */
type Edit = string | boolean;

function shown(value: SettingValue): Edit {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return showNumber(value);
  return value ?? "";
}

function describe(field: SettingField, value: SettingValue): string {
  if (typeof value === "boolean") return value ? "an" : "aus";
  if (value === null || value === "") return "leer";
  if (field.kind === "choice") return field.options.find((o) => o.value === value)?.label ?? String(value);
  return `${typeof value === "number" ? showNumber(value) : value}${field.unit ? ` ${field.unit}` : ""}`;
}

/** Wert fürs Speichern oder eine Fehlermeldung zum Feld. */
export function parseEdit(field: SettingField, edit: Edit): { value: SettingValue } | { error: string } {
  if (typeof edit === "boolean") return { value: edit };
  if (field.kind !== "int" && field.kind !== "float") return { value: edit.trim() };
  if (!edit.trim() && field.optional) return { value: null };
  const n = parseNumber(edit);
  if (n === null) return { error: "Bitte eine Zahl eingeben." };
  if (field.kind === "int" && !Number.isInteger(n)) return { error: "Bitte eine ganze Zahl eingeben." };
  if ((field.min !== null && n < field.min) || (field.max !== null && n > field.max)) {
    return { error: `Erlaubt ist ${showNumber(field.min ?? 0)} bis ${showNumber(field.max ?? 0)}.` };
  }
  return { value: n };
}

function Control({ field, value, onChange }: { field: SettingField; value: Edit; onChange: (v: Edit) => void }) {
  if (typeof value === "boolean") return <Switch on={value} label={field.label} onChange={onChange} />;
  if (field.kind === "choice") {
    // Steht in der .env etwas anderes, bleibt es wählbar.
    const extra = [field.value, field.default].filter(
      (v, i, all): v is string =>
        typeof v === "string" && all.indexOf(v) === i && !field.options.some((o) => o.value === v),
    );
    return (
      <select aria-label={field.label} className="adm-select" value={value} onChange={(e) => onChange(e.target.value)}>
        {[...field.options, ...extra.map((v) => ({ value: v, label: v }))].map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    );
  }
  const numeric = field.kind !== "text";
  return (
    <span className="flex items-center gap-2">
      <input
        aria-label={field.label}
        className={`adm-input ${numeric ? "!w-24 text-right tabular-nums" : "sm:!w-72"}`}
        inputMode={numeric ? "decimal" : undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      {field.unit && <span className="text-sm text-[var(--adm-muted)]">{field.unit}</span>}
    </span>
  );
}

export default function SettingsPage() {
  const { connected, reloadOverview, reloadDevices, toast } = useAdmin();
  const { data, error, reload, setData } = useLoad(api.settings, [connected]);
  const [edits, setEdits] = useState<Record<string, Edit>>({});
  const [reset, setReset] = useState<string[]>([]);
  const [failure, setFailure] = useState<string | null>(null);
  const [password, setPassword] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const fields = useMemo(() => data?.fields ?? [], [data]);
  const groups = [...new Set(fields.map((f) => f.group))];
  const dirty = fields.filter((f) => f.key in edits || reset.includes(f.key));
  const errors = new Map<string, string>();
  const values: Record<string, SettingValue> = {};
  for (const f of dirty) {
    const edit = edits[f.key];
    if (edit === undefined) continue;
    const parsed = parseEdit(f, edit);
    if ("error" in parsed) errors.set(f.key, parsed.error);
    else values[f.key] = parsed.value;
  }

  const change = (f: SettingField, value: Edit) => {
    setReset((r) => r.filter((k) => k !== f.key));
    setEdits((all) => {
      const next = { ...all, [f.key]: value };
      if (value === shown(f.value)) delete next[f.key];
      return next;
    });
  };
  const discard = () => {
    setEdits({});
    setReset([]);
    setFailure(null);
  };
  const undoToDefault = (f: SettingField) => {
    setEdits(({ [f.key]: _, ...rest }) => rest);
    setReset((r) => [...r, f.key]);
  };

  const save = async (withPassword?: string) => {
    setBusy(true);
    try {
      const result = await api.saveSettings(values, reset, withPassword);
      setData({ error: null, fields: result.fields });
      discard();
      setPassword(null);
      setPasswordError(null);
      toast("Einstellungen gespeichert.");
      await Promise.all([reloadOverview(), reloadDevices()]);
    } catch (e) {
      // 403 heißt: Cat dürfte danach mehr schalten, das geht nur mit Passwort.
      if (e instanceof ApiError && (e.status === 403 || (withPassword !== undefined && e.status === 429))) {
        setPassword("");
        setPasswordError(withPassword === undefined ? null : e.message);
      } else {
        setPassword(null);
        setFailure(message(e));
      }
    }
    setBusy(false);
  };

  return (
    <>
      <PageTitle
        title="Einstellungen"
        intro="Was du hier änderst, gilt vor der .env auf dem Server. Passwörter, Tokens und Netzwerk stehen weiterhin nur dort."
      />
      <div className="grid gap-4 pb-20">
        {error && (
          <Notice>
            {error}{" "}
            <button type="button" className="underline" onClick={() => void reload()}>
              Noch einmal laden
            </button>
          </Notice>
        )}
        {data?.error && <Notice>{data.error}</Notice>}
        {!data && !error && <Loading />}
        {groups.map((group) => (
          <Card key={group} title={group} flush>
            <ul>
              {fields
                .filter((f) => f.group === group)
                .map((f) => {
                  const willReset = reset.includes(f.key);
                  const value = willReset ? shown(f.default) : (edits[f.key] ?? shown(f.value));
                  const problem = errors.get(f.key);
                  return (
                    <li key={f.key} className={`adm-row ${f.kind === "bool" ? "" : "flex-wrap"}`}>
                      <div className="min-w-0 flex-[1_1_16rem]">
                        <div>{f.label}</div>
                        <div className="max-w-[60ch] text-sm text-[var(--adm-muted)]">
                          {f.help}
                          {f.changed && !willReset && ` In der .env: ${describe(f, f.default)}.`}
                          {f.pending && " Gilt nach dem Neustart."}
                        </div>
                        {problem && (
                          <div role="alert" className="text-sm text-[var(--adm-bad)]">
                            {problem}
                          </div>
                        )}
                      </div>
                      <div className="flex max-w-full items-center gap-2">
                        {f.changed && !willReset && (
                          <Button
                            icon={mdiRestore}
                            label={`${f.label} auf den Wert der .env zurücksetzen`}
                            onClick={() => undoToDefault(f)}
                          />
                        )}
                        <Control field={f} value={value} onChange={(v) => change(f, v)} />
                      </div>
                    </li>
                  );
                })}
            </ul>
          </Card>
        ))}
      </div>
      {dirty.length > 0 && (
        <div className="sticky bottom-3 z-10 grid gap-3 rounded-xl border border-[var(--adm-accent)] bg-[var(--adm-raise)] p-3">
          {failure && <Notice>{failure}</Notice>}
          <div className="flex flex-wrap items-center gap-2">
            <span className="mr-auto text-sm">
              {count(dirty.length, "Änderung", "Änderungen")} noch nicht gespeichert
            </span>
            <Button onClick={discard}>Verwerfen</Button>
            <Button tone="primary" disabled={busy || errors.size > 0} onClick={() => void save()}>
              Speichern
            </Button>
          </div>
        </div>
      )}
      {password !== null && (
        <Dialog
          title="Passwort bestätigen"
          onClose={() => setPassword(null)}
          onSubmit={() => void save(password)}
          footer={
            <>
              <Button onClick={() => setPassword(null)}>Abbrechen</Button>
              <Button type="submit" tone="primary" disabled={busy || !password}>
                Bestätigen
              </Button>
            </>
          }
        >
          <p className="text-sm">Danach darf Cat mehr Geräte schalten als jetzt.</p>
          {passwordError && <Notice>{passwordError}</Notice>}
          <Labeled label="Dein Cat-Passwort">
            <input
              type="password"
              autoComplete="current-password"
              className="adm-input"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Labeled>
        </Dialog>
      )}
    </>
  );
}
