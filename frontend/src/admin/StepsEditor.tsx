import { mdiArrowDown, mdiArrowUp, mdiClose, mdiDelete, mdiPlus } from "@mdi/js";
import { useAdmin } from "./data";
import { type DeviceType } from "../protocol";
import { type AdminDevice, type Op, type SceneRow, type ScriptRow, type Step, api } from "./api";
import { Button, CodeInput, Labeled } from "./ui";
import { useLoad } from "./useLoad";

type Kind = Step["do"];

const LABEL: Record<Kind, string> = {
  set: "Gerät schalten",
  get: "Gerät ablesen",
  say: "Etwas sagen",
  wait: "Warten",
  scene: "Szenario starten",
  assistant: "Alltagsbefehl (Timer, Liste, Durchsage …)",
  script: "Python-Skript ausführen",
  weather: "Wetter nachsehen",
  write: "KI schreibt einen Text",
  if: "Wenn … dann",
  repeat: "Wiederholen",
  python: "Python direkt im Ablauf",
};

export const OPS: [Op, string][] = [
  ["==", "ist"],
  ["!=", "ist nicht"],
  [">", "größer als"],
  [">=", "mindestens"],
  ["<", "kleiner als"],
  ["<=", "höchstens"],
];

function fresh(kind: Kind): Step {
  switch (kind) {
    case "set":
      return { do: "set", device: "", command: "on" };
    case "get":
      return { do: "get", device: "", into: "wert" };
    case "say":
      return { do: "say", text: "" };
    case "wait":
      return { do: "wait", seconds: 5 };
    case "scene":
      return { do: "scene", name: "" };
    case "weather":
      return { do: "weather" };
    case "assistant":
      return { do: "assistant", command: "" };
    case "script":
      return { do: "script", script: "", args: {}, into: "ergebnis" };
    case "write":
      return { do: "write", prompt: "", into: "geschrieben" };
    case "python":
      return { do: "python", code: "print(1 + 1)", into: "ergebnis" };
    case "if":
      return { do: "if", left: "", op: "==", right: "", then: [], else: [] };
    case "repeat":
      return { do: "repeat", times: 2, steps: [] };
  }
}

const COMMANDS: Partial<Record<DeviceType, [string, string][]>> = {
  light: [["on", "einschalten"], ["off", "ausschalten"]],
  switch: [["on", "einschalten"], ["off", "ausschalten"]],
  dimmer: [["on", "einschalten"], ["off", "ausschalten"]],
  shutter: [["up", "öffnen"], ["down", "schließen"], ["stop", "anhalten"]],
  lock: [["lock", "abschließen"], ["unlock", "aufschließen"]],
  door: [["open", "öffnen"], ["close", "schließen"]],
  garage: [["open", "öffnen"], ["close", "schließen"]],
};

export interface Sources {
  devices: AdminDevice[];
  scenes: SceneRow[];
  scripts: ScriptRow[];
}

/** Was in Schritten zur Auswahl steht. */
export function useSources(): Sources {
  const { devices, connected } = useAdmin();
  const scenes = useLoad(api.scenes, [connected]);
  const scripts = useLoad(api.scripts, [connected]);
  return { devices: devices ?? [], scenes: scenes.data ?? [], scripts: scripts.data?.scripts ?? [] };
}

export function DeviceSelect({
  value,
  onChange,
  devices,
  spoken,
  label = "Gerät",
}: {
  value: string;
  onChange: (id: string) => void;
  devices: AdminDevice[];
  /** Satz mit {geraet}: das gesagte Gerät steht auch zur Wahl. */
  spoken?: boolean;
  label?: string;
}) {
  const rooms = new Map<string, AdminDevice[]>();
  for (const d of devices) rooms.set(d.room, [...(rooms.get(d.room) ?? []), d]);
  const known = value === "" || devices.some((d) => d.id === value) || (spoken && value === "{geraet}");
  return (
    <select
      aria-label={label}
      className="adm-select min-w-40 flex-1"
      required
      value={value}
      onChange={(e) => onChange(e.target.value)}
    >
      <option value="">Gerät wählen …</option>
      {spoken && <option value="{geraet}">Das gesagte Gerät</option>}
      {!known && <option value={value}>{value}</option>}
      {[...rooms]
        .sort(([a], [b]) => a.localeCompare(b, "de"))
        .map(([room, rows]) => (
          <optgroup key={room} label={room || "Ohne Raum"}>
            {rows.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </optgroup>
        ))}
    </select>
  );
}

function CommandInput({
  type,
  value,
  onChange,
}: {
  type: DeviceType | null;
  value: string;
  onChange: (v: string) => void;
}) {
  const options: [string, string][] =
    type === null
      ? [["on", "einschalten"], ["off", "ausschalten"], ["up", "öffnen"], ["down", "schließen"]]
      : (COMMANDS[type] ?? []);
  const valued = type === null || type === "dimmer" || type === "shutter" || type === "thermostat";
  const fixed = options.some(([v]) => v === value);
  return (
    <div className="flex min-w-0 items-center gap-2">
      {options.length > 0 && (
        <select
          aria-label="Befehl"
          className="adm-select"
          value={fixed ? value : "wert"}
          onChange={(e) => onChange(e.target.value === "wert" ? "50" : e.target.value)}
        >
          {options.map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
          {(valued || !fixed) && <option value="wert">auf Wert …</option>}
        </select>
      )}
      {(!fixed || options.length === 0) && (
        <>
          <input
            aria-label="Wert"
            className="adm-input !w-24"
            required
            maxLength={40}
            value={value}
            onChange={(e) => onChange(e.target.value)}
          />
          <span className="text-sm text-[var(--adm-muted)]">{type === "thermostat" ? "°C" : "%"}</span>
        </>
      )}
    </div>
  );
}

function SetFields({ step, set, sources, slots }: FieldProps<"set">) {
  const ids = Array.isArray(step.device) ? step.device : [step.device];
  const { devices } = sources;
  const typeOf = (id: string) => devices.find((d) => d.id === id)?.type ?? null;
  const usable = devices.filter((d) => d.can_control);
  const put = (next: string[]) => {
    const device = next.length === 1 ? (next[0] ?? "") : next;
    const before = typeOf(ids[0] ?? "");
    const type = typeOf(next[0] ?? "");
    // Ein Licht kennt kein "schließen": beim Wechsel der Art mit dem ersten Befehl anfangen.
    const command =
      type === before ? step.command : type === "thermostat" ? "21" : (COMMANDS[type ?? "light"]?.[0]?.[0] ?? "on");
    set({ ...step, device, command });
  };
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-2">
      {ids.map((id, i) => (
        <div key={i} className="flex items-center gap-2">
          <DeviceSelect
            value={id}
            devices={usable}
            spoken={slots.includes("geraet")}
            onChange={(next) => put(ids.map((old, j) => (j === i ? next : old)))}
          />
          {ids.length > 1 && (
            <Button icon={mdiClose} label="Gerät entfernen" onClick={() => put(ids.filter((_, j) => j !== i))} />
          )}
        </div>
      ))}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <CommandInput type={typeOf(ids[0] ?? "")} value={step.command} onChange={(command) => set({ ...step, command })} />
        <Button icon={mdiPlus} onClick={() => put([...ids, ""])}>
          Weiteres Gerät
        </Button>
      </div>
    </div>
  );
}

function Into({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <Labeled label="Ergebnis merken als" hint={`Später mit {${value || "name"}} verwenden.`}>
      <input
        className="adm-input"
        required
        pattern="[a-z][a-z0-9_]{0,30}"
        title="Kleinbuchstaben, Ziffern und Unterstrich"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </Labeled>
  );
}

function ScriptFields({ step, set, sources }: FieldProps<"script">) {
  const script = sources.scripts.find((s) => s.id === step.script || s.name === step.script);
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
      <select
        aria-label="Skript"
        className="adm-select !w-full"
        required
        value={script?.id ?? step.script}
        onChange={(e) => set({ ...step, script: e.target.value, args: {} })}
      >
        <option value="">Skript wählen …</option>
        {!script && step.script && <option value={step.script}>{step.script}</option>}
        {sources.scripts.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </select>
      {sources.scripts.length === 0 && (
        <p className="text-sm text-[var(--adm-muted)]">Es gibt noch keine Skripte. Lege sie unter „Python-Skripte“ an.</p>
      )}
      {script?.params.map((p) => (
        <Labeled key={p.name} label={p.name}>
          <input
            className="adm-input"
            required={p.required}
            placeholder={p.required ? "Wert oder Platzhalter wie {zahl}" : `Vorgabe: ${p.default || "leer"}`}
            value={step.args[p.name] ?? ""}
            onChange={(e) => {
              const args = { ...step.args, [p.name]: e.target.value };
              if (!e.target.value) delete args[p.name];
              set({ ...step, args });
            }}
          />
        </Labeled>
      ))}
      <Into value={step.into} onChange={(into) => set({ ...step, into })} />
    </div>
  );
}

type StepOf<K extends Kind> = Extract<Step, { do: K }>;
interface FieldProps<K extends Kind> {
  step: StepOf<K>;
  set: (step: Step) => void;
  sources: Sources;
  slots: string[];
}

function Fields({ step, set, sources, slots, depth }: FieldProps<Kind> & { depth: number }) {
  switch (step.do) {
    case "set":
      return <SetFields step={step} set={set} sources={sources} slots={slots} />;
    case "get":
      return (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <DeviceSelect
            value={step.device}
            devices={sources.devices}
            spoken={slots.includes("geraet")}
            onChange={(device) => set({ ...step, device })}
          />
          <Into value={step.into} onChange={(into) => set({ ...step, into })} />
        </div>
      );
    case "say":
      return (
        <input
          aria-label="Text"
          className="adm-input"
          required
          maxLength={600}
          value={step.text}
          onChange={(e) => set({ ...step, text: e.target.value })}
        />
      );
    case "wait":
      return (
        <label className="flex items-center gap-2 text-sm">
          <input
            aria-label="Sekunden"
            className="adm-input !w-28"
            type="number"
            min={0.5}
            max={7200}
            step={0.5}
            required
            value={step.seconds || ""}
            onChange={(e) => set({ ...step, seconds: Number(e.target.value) })}
          />
          Sekunden
        </label>
      );
    case "scene":
      return (
        <select
          aria-label="Szenario"
          className="adm-select !w-full"
          required
          value={step.name}
          onChange={(e) => set({ ...step, name: e.target.value })}
        >
          <option value="">Szenario wählen …</option>
          {step.name && !sources.scenes.some((s) => s.name === step.name) && (
            <option value={step.name}>{step.name}</option>
          )}
          {sources.scenes.map((s) => (
            <option key={s.trigger} value={s.name}>
              {s.name} ({s.area})
            </option>
          ))}
        </select>
      );
    case "weather":
      return (
        <p className="text-sm text-[var(--adm-muted)]">
          Danach verfügbar: {"{wetter_temperatur}, {wetter_lage}, {wetter_regen}, {wetter_heute_max}, {wetter_morgen_lage}"} und
          weitere.
        </p>
      );
    case "assistant":
      return (
        <input
          aria-label="Befehl"
          className="adm-input"
          required
          maxLength={300}
          placeholder="zum Beispiel: Stell einen Timer auf 10 Minuten"
          value={step.command}
          onChange={(e) => set({ ...step, command: e.target.value })}
        />
      );
    case "script":
      return <ScriptFields step={step} set={set} sources={sources} slots={slots} />;
    case "write":
      return (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <input
            aria-label="Auftrag"
            className="adm-input"
            required
            maxLength={600}
            placeholder="zum Beispiel: Schreib einen kurzen Guten-Morgen-Gruß"
            value={step.prompt}
            onChange={(e) => set({ ...step, prompt: e.target.value })}
          />
          <p className="text-sm text-[var(--adm-muted)]">Dauert einige Sekunden, weil das Modell dafür nachdenkt.</p>
          <Into value={step.into} onChange={(into) => set({ ...step, into })} />
        </div>
      );
    case "python":
      return (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <CodeInput label="Code" rows={6} value={step.code} onChange={(code) => set({ ...step, code })} />
          <Into value={step.into} onChange={(into) => set({ ...step, into })} />
        </div>
      );
    case "if":
      return (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <input
              aria-label="Wert links"
              className="adm-input min-w-0 !w-32 flex-1"
              required
              placeholder="{wert}"
              value={step.left}
              onChange={(e) => set({ ...step, left: e.target.value })}
            />
            <select
              aria-label="Vergleich"
              className="adm-select"
              value={step.op}
              onChange={(e) => set({ ...step, op: e.target.value as Op })}
            >
              {OPS.map(([op, label]) => (
                <option key={op} value={op}>
                  {label}
                </option>
              ))}
            </select>
            <input
              aria-label="Wert rechts"
              className="adm-input min-w-0 !w-32 flex-1"
              required
              value={step.right}
              onChange={(e) => set({ ...step, right: e.target.value })}
            />
          </div>
          <div className="text-sm font-medium">Dann</div>
          <StepsEditor steps={step.then} sources={sources} slots={slots} depth={depth + 1} onChange={(then) => set({ ...step, then })} />
          <div className="text-sm font-medium">Sonst</div>
          <StepsEditor
            steps={step.else}
            sources={sources}
            slots={slots}
            depth={depth + 1}
            onChange={(other) => set({ ...step, else: other })}
          />
        </div>
      );
    case "repeat":
      return (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <label className="flex items-center gap-2 text-sm">
            <input
              aria-label="Wie oft"
              className="adm-input !w-24"
              type="number"
              min={1}
              max={20}
              required
              value={step.times || ""}
              onChange={(e) => set({ ...step, times: Number(e.target.value) })}
            />
            Mal
          </label>
          <StepsEditor steps={step.steps} sources={sources} slots={slots} depth={depth + 1} onChange={(steps) => set({ ...step, steps })} />
        </div>
      );
  }
}

/** Liste von Schritten zum Zusammenklicken, für Quick-Responses und Skills. */
export default function StepsEditor({
  steps,
  onChange,
  sources,
  slots = [],
  depth = 1,
}: {
  steps: Step[];
  onChange: (steps: Step[]) => void;
  sources: Sources;
  /** Platzhalter aus den Sätzen, zum Beispiel "zahl". */
  slots?: string[];
  depth?: number;
}) {
  const replace = (i: number, step: Step) => onChange(steps.map((s, j) => (j === i ? step : s)));
  const move = (i: number, by: number) => {
    const next = [...steps];
    const [step] = next.splice(i, 1);
    if (step) next.splice(i + by, 0, step);
    onChange(next);
  };
  const kinds = (Object.keys(LABEL) as Kind[]).filter((k) => depth < 3 || (k !== "if" && k !== "repeat"));
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-2">
      {steps.map((step, i) => (
        <div key={i} className="adm-step">
          <div className="mb-2 flex items-center gap-1">
            <span className="mr-auto min-w-0 text-sm font-medium">
              {i + 1}. {LABEL[step.do]}
            </span>
            {steps.length > 1 && (
              <>
                <Button icon={mdiArrowUp} label={`Schritt ${i + 1} nach oben`} disabled={i === 0} onClick={() => move(i, -1)} />
                <Button
                  icon={mdiArrowDown}
                  label={`Schritt ${i + 1} nach unten`}
                  disabled={i === steps.length - 1}
                  onClick={() => move(i, 1)}
                />
              </>
            )}
            <Button icon={mdiDelete} label={`Schritt ${i + 1} löschen`} onClick={() => onChange(steps.filter((_, j) => j !== i))} />
          </div>
          <Fields step={step} set={(next) => replace(i, next)} sources={sources} slots={slots} depth={depth} />
        </div>
      ))}
      <select
        aria-label="Schritt hinzufügen"
        className="adm-select"
        value=""
        onChange={(e) => e.target.value && onChange([...steps, fresh(e.target.value as Kind)])}
      >
        <option value="">Schritt hinzufügen …</option>
        {kinds.map((k) => (
          <option key={k} value={k}>
            {LABEL[k]}
          </option>
        ))}
      </select>
    </div>
  );
}

/** Namen, unter denen Schritte ihr Ergebnis merken. */
export function resultsOf(steps: Step[]): string[] {
  return [...new Set(steps.flatMap((s) => ("into" in s && s.into ? [s.into] : [])))];
}

/** Platzhalter, die in den Sätzen vorkommen. */
export function slotsIn(phrases: string): string[] {
  return [...new Set([...phrases.matchAll(/\{([a-z]+\d?)\}/g)].map((m) => m[1] ?? ""))];
}
