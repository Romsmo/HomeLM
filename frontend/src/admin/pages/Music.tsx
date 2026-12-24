import { mdiDelete, mdiPause, mdiPencil, mdiPlay, mdiPlus, mdiSkipNext, mdiSkipPrevious, mdiSpeaker } from "@mdi/js";
import { useEffect, useState } from "react";
import { type Amp, ECHO, type MusicConfig, type MusicOverview, musicApi } from "../../lib/music";
import { message, useAdmin } from "../data";
import { Button, Card, Dialog, Empty, Icon, Labeled, Loading, Notice, PageTitle, RoomInput, Row } from "../ui";
import { useLoad } from "../useLoad";
import AppleLogin from "./AppleLogin";

const POLL_MS = 5000;
const NEW_AMP: Amp = { id: "", name: "", host: "", room: "", mode: "auto", start_volume: 25, max_volume: 60 };

const MODES: { value: Amp["mode"]; label: string }[] = [
  { value: "auto", label: "Automatisch (empfohlen)" },
  { value: "1", label: "AirPlay 1" },
  { value: "1auth", label: "AirPlay 1 mit Prüfung" },
  { value: "2", label: "AirPlay 2" },
];

function AmpDialog({ amp, onClose, onSave }: { amp: Amp; onClose: () => void; onSave: (amp: Amp) => Promise<void> }) {
  const { rooms } = useAdmin();
  const [draft, setDraft] = useState(amp);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (part: Partial<Amp>) => setDraft((d) => ({ ...d, ...part }));
  const save = async () => {
    setBusy(true);
    try {
      await onSave(draft);
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };
  return (
    <Dialog
      title={amp.id ? `${amp.name} bearbeiten` : "Anlage hinzufügen"}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose}>Abbrechen</Button>
          <Button type="submit" tone="primary" disabled={busy}>
            Speichern
          </Button>
        </>
      }
    >
      {error && <Notice>{error}</Notice>}
      <Labeled label="Name" hint="So nennst du sie beim Sprechen, zum Beispiel „auf der Yamaha“.">
        <input
          className="adm-input"
          required
          maxLength={40}
          value={draft.name}
          onChange={(e) => set({ name: e.target.value })}
        />
      </Labeled>
      <Labeled label="Adresse im Heimnetz" hint="Gib der Anlage im Router eine feste Adresse, sonst findet Cat sie irgendwann nicht mehr.">
        <input
          className="adm-input"
          required
          placeholder="192.168.1.31"
          value={draft.host}
          onChange={(e) => set({ host: e.target.value.trim() })}
        />
      </Labeled>
      <Labeled label="Raum">
        <RoomInput value={draft.room} onChange={(room) => set({ room })} rooms={rooms} />
      </Labeled>
      <div className="grid gap-4 sm:grid-cols-2">
        <Labeled label="Startlautstärke in %" hint="Gilt, wenn die Anlage vorher aus war.">
          <input
            className="adm-input"
            type="number"
            required
            min={1}
            max={100}
            value={draft.start_volume}
            onChange={(e) => set({ start_volume: e.target.valueAsNumber || 0 })}
          />
        </Labeled>
        <Labeled label="Höchste Lautstärke in %" hint="Lauter stellt Cat nie.">
          <input
            className="adm-input"
            type="number"
            required
            min={1}
            max={100}
            value={draft.max_volume}
            onChange={(e) => set({ max_volume: e.target.valueAsNumber || 0 })}
          />
        </Labeled>
      </div>
      <Labeled label="Verbindung" hint="Ändere das nur, wenn „Automatisch“ keinen Ton bringt.">
        <select
          className="adm-select"
          value={draft.mode}
          onChange={(e) => set({ mode: e.target.value as Amp["mode"] })}
        >
          {MODES.map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </select>
      </Labeled>
    </Dialog>
  );
}

function Player({ data, reload }: { data: MusicOverview; reload: () => Promise<void> }) {
  const { toast } = useAdmin();
  const [wish, setWish] = useState("");
  const [busy, setBusy] = useState(false);
  const { status, config } = data;
  const act = async (action: () => Promise<unknown>) => {
    setBusy(true);
    try {
      const result = (await action()) as { message?: string };
      if (result.message) toast(result.message);
    } catch (e) {
      toast(message(e), "error");
    }
    setBusy(false);
    await reload();
  };
  const current = config.amps.find((a) => a.name === data.place)?.id ?? (data.place ? ECHO : "");
  return (
    <Card title="Jetzt läuft">
      <div className="grid gap-4">
        {status.error && <Notice>{status.error}</Notice>}
        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1 basis-48">
            <div className="[overflow-wrap:anywhere]">{status.title || "Gerade läuft nichts."}</div>
            <div className="text-sm text-[var(--adm-muted)] [overflow-wrap:anywhere]">
              {[status.artist, data.place].filter(Boolean).join(", ")}
            </div>
          </div>
          <div className="flex gap-2">
            <Button
              icon={mdiSkipPrevious}
              label="Vorheriger Titel"
              disabled={busy || !status.title}
              onClick={() => void act(() => musicApi.control("previous"))}
            />
            <Button
              icon={status.playing ? mdiPause : mdiPlay}
              label={status.playing ? "Pause" : "Weiterspielen"}
              disabled={busy || !status.title}
              onClick={() => void act(() => musicApi.control(status.playing ? "pause" : "play"))}
            />
            <Button
              icon={mdiSkipNext}
              label="Nächster Titel"
              disabled={busy || !status.title}
              onClick={() => void act(() => musicApi.control("next"))}
            />
          </div>
        </div>
        <form
          className="flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void act(() => musicApi.play(wish));
          }}
        >
          <input
            className="adm-input min-w-0 flex-1 basis-48"
            aria-label="Was soll laufen?"
            placeholder="Queen, Album Thriller, meine Playlist Sport …"
            required
            maxLength={200}
            value={wish}
            onChange={(e) => setWish(e.target.value)}
          />
          <Button type="submit" tone="primary" icon={mdiPlay} disabled={busy}>
            Abspielen
          </Button>
        </form>
        {status.title && config.amps.length > 0 && (
          <label className="flex flex-wrap items-center gap-2 text-sm">
            Musik verschieben nach
            <select
              className="adm-select"
              disabled={busy}
              value={current}
              onChange={(e) => void act(() => musicApi.output(e.target.value))}
            >
              <Outputs config={config} />
            </select>
          </label>
        )}
      </div>
    </Card>
  );
}

function Outputs({ config }: { config: MusicConfig }) {
  return (
    <>
      <option value={ECHO}>Echo</option>
      {config.amps.map((a) => (
        <option key={a.id} value={a.id}>
          {a.name}
        </option>
      ))}
    </>
  );
}

function Places({ data, onSave }: { data: MusicOverview; onSave: (config: MusicConfig) => Promise<void> }) {
  const { toast } = useAdmin();
  const { config } = data;
  const save = async (next: MusicConfig) => {
    try {
      await onSave(next);
      toast("Gespeichert.");
    } catch (e) {
      toast(message(e), "error");
    }
  };
  const roomNames = [...new Set([...data.echo_rooms, ...Object.keys(config.rooms)])];
  const setRoom = (room: string, output: string) => {
    const rooms = { ...config.rooms };
    if (output) rooms[room] = output;
    else delete rooms[room];
    void save({ ...config, rooms });
  };
  const standard = config.amps.find((a) => a.id === config.default);
  return (
    <Card title="Wo Musik läuft">
      <div className="grid gap-5">
        <fieldset className="grid gap-3">
          <legend className="sr-only">Standard für Musik</legend>
          <Choice
            checked={config.default === ECHO}
            onChange={() => void save({ ...config, default: ECHO })}
            title="Auf dem Echo, mit dem du sprichst"
            sub="Musik und Antworten kommen beide aus dem Echo."
          />
          {config.amps.map((a) => (
            <Choice
              key={a.id}
              checked={config.default === a.id}
              onChange={() => void save({ ...config, default: a.id })}
              title={`Auf der Anlage „${a.name}“`}
              sub="Der Echo ist dann nur zum Sprechen da. Musik läuft immer über die Anlage."
            />
          ))}
        </fieldset>
        {config.amps.length === 0 && (
          <p className="text-sm text-[var(--adm-muted)]">
            Füge unten eine Anlage hinzu, wenn der Echo nur zum Sprechen da sein soll.
          </p>
        )}
        {config.amps.length > 0 && roomNames.length > 0 && (
          <div className="grid gap-2">
            <h3 className="text-sm font-medium">Ausnahmen je Echo</h3>
            {roomNames.map((room) => (
              <label key={room} className="flex flex-wrap items-center justify-between gap-2 text-sm">
                Echo in: {room}
                <select
                  className="adm-select"
                  value={config.rooms[room] ?? ""}
                  onChange={(e) => setRoom(room, e.target.value)}
                >
                  <option value="">Wie oben ({standard?.name ?? "Echo"})</option>
                  <Outputs config={config} />
                </select>
              </label>
            ))}
          </div>
        )}
        <p className="text-sm text-[var(--adm-muted)]">
          Mit „Spiel Queen auf dem Echo“ oder „auf der Anlage“ wählst du es für dieses eine Mal anders.
        </p>
      </div>
    </Card>
  );
}

function Choice({
  checked,
  onChange,
  title,
  sub,
}: {
  checked: boolean;
  onChange: () => void;
  title: string;
  sub: string;
}) {
  return (
    <label className="flex cursor-pointer items-start gap-3">
      <input type="radio" name="music-default" className="mt-1 accent-cyan-400" checked={checked} onChange={onChange} />
      <span>
        <span className="block">{title}</span>
        <span className="block text-sm text-[var(--adm-muted)]">{sub}</span>
      </span>
    </label>
  );
}

function Amps({ config, onSave }: { config: MusicConfig; onSave: (config: MusicConfig) => Promise<void> }) {
  const { toast } = useAdmin();
  const [edit, setEdit] = useState<Amp | null>(null);
  const [remove, setRemove] = useState<Amp | null>(null);
  const store = async (amp: Amp) => {
    const amps = amp.id ? config.amps.map((a) => (a.id === amp.id ? amp : a)) : [...config.amps, amp];
    await onSave({ ...config, amps });
    setEdit(null);
  };
  const drop = async (amp: Amp) => {
    try {
      await onSave({
        amps: config.amps.filter((a) => a.id !== amp.id),
        default: config.default === amp.id ? ECHO : config.default,
        rooms: Object.fromEntries(Object.entries(config.rooms).filter(([, output]) => output !== amp.id)),
      });
    } catch (e) {
      toast(message(e), "error");
    }
    setRemove(null);
  };
  return (
    <>
      <Card
        title="Anlagen mit AirPlay"
        flush
        action={
          <Button icon={mdiPlus} onClick={() => setEdit(NEW_AMP)}>
            Hinzufügen
          </Button>
        }
      >
        {config.amps.length === 0 && <Empty>Noch keine Anlage, zum Beispiel der Yamaha im Wohnzimmer.</Empty>}
        <ul>
          {config.amps.map((a) => (
            <Row
              key={a.id}
              icon={<Icon path={mdiSpeaker} />}
              title={a.name}
              sub={`${[a.room, a.host].filter(Boolean).join(", ")}, höchstens ${a.max_volume} %`}
            >
              <Button icon={mdiPencil} label={`${a.name} bearbeiten`} onClick={() => setEdit(a)} />
              <Button icon={mdiDelete} tone="danger" label={`${a.name} entfernen`} onClick={() => setRemove(a)} />
            </Row>
          ))}
        </ul>
      </Card>
      {edit && <AmpDialog amp={edit} onClose={() => setEdit(null)} onSave={store} />}
      {remove && (
        <Dialog
          title={`${remove.name} entfernen?`}
          onClose={() => setRemove(null)}
          footer={
            <>
              <Button onClick={() => setRemove(null)}>Abbrechen</Button>
              <Button tone="danger" onClick={() => void drop(remove)}>
                Entfernen
              </Button>
            </>
          }
        >
          <p className="text-sm">Musik, die dort lief, kommt danach aus dem Echo. An der Anlage selbst ändert sich nichts.</p>
        </Dialog>
      )}
    </>
  );
}

function Account({ data, reload }: { data: MusicOverview; reload: () => Promise<void> }) {
  const { toast } = useAdmin();
  const [open, setOpen] = useState(false);
  const signedIn = data.status.signed_in;
  const signOut = async () => {
    try {
      await musicApi.signOut();
      toast("Von Apple Music abgemeldet.");
    } catch (e) {
      toast(message(e), "error");
    }
    await reload();
  };
  if (open) {
    return (
      <Card title="Bei Apple Music anmelden">
        <AppleLogin
          onDone={(ok) => {
            setOpen(false);
            if (ok) toast("Bei Apple Music angemeldet.");
            void reload();
          }}
        />
      </Card>
    );
  }
  return (
    <Card title="Apple Music">
      <div className="grid gap-3">
        <p className="text-sm">
          {signedIn === true && "Angemeldet."}
          {signedIn === false && "Noch nicht angemeldet. Ohne Anmeldung laufen höchstens kurze Ausschnitte."}
          {signedIn == null && "Der Player schläft gerade. Öffne die Anmeldung, dann siehst du, ob du angemeldet bist."}
        </p>
        {!data.secure && signedIn !== true && (
          <Notice tone="info">
            Die Anmeldung geht nur über die sichere Adresse von Cat (https), damit dein Passwort nicht offen durchs
            Heimnetz geht. Öffne die Verwaltung dort noch einmal.
          </Notice>
        )}
        <div className="flex flex-wrap gap-2">
          {signedIn !== true && (
            <Button tone="primary" disabled={!data.secure || !data.reachable} onClick={() => setOpen(true)}>
              Anmeldung öffnen
            </Button>
          )}
          {signedIn === true && <Button onClick={() => void signOut()}>Abmelden</Button>}
        </div>
      </div>
    </Card>
  );
}

function OpenhabFiles() {
  const { toast } = useAdmin();
  const [files, setFiles] = useState<{ things: string; items: string } | null>(null);
  const show = async () => {
    try {
      setFiles(await musicApi.openhabFiles());
    } catch (e) {
      toast(message(e), "error");
    }
  };
  return (
    <Card title="Player in openHAB">
      <div className="grid gap-3">
        <p className="max-w-[65ch] text-sm">
          Mit diesen zwei Dateien erscheint Cats Musik als Player in openHAB, mit Titel, Lautstärke und Ausgabe. Sie
          nutzen das HTTP-Binding. Die erste enthält ein Token, gib sie nicht weiter.
        </p>
        {!files && (
          <div>
            <Button onClick={() => void show()}>Dateien anzeigen</Button>
          </div>
        )}
        {files &&
          (
            [
              ["conf/things/catmusic.things", files.things],
              ["conf/items/catmusic.items", files.items],
            ] as const
          ).map(([name, content]) => (
            <div key={name} className="min-w-0">
              <code className="text-sm">{name}</code>
              <pre className="mt-1 max-h-64 overflow-auto rounded-lg bg-[var(--adm-bg)] p-3 text-sm select-all">
                {content}
              </pre>
            </div>
          ))}
      </div>
    </Card>
  );
}

export default function Music() {
  const { connected } = useAdmin();
  const { data, error, reload } = useLoad(musicApi.overview, [connected]);
  useEffect(() => {
    const timer = setInterval(() => void reload(), POLL_MS);
    return () => clearInterval(timer);
  }, [reload]);

  const save = async (config: MusicConfig) => {
    await musicApi.saveConfig(config);
    await reload();
  };

  return (
    <>
      <PageTitle
        title="Musik"
        intro="Apple Music auf dem Echo oder über deine Anlage. Sag zum Beispiel „Spiel Queen“, „Nächstes Lied“ oder „Was läuft gerade?“."
      />
      <div className="grid gap-4">
        {error && <Notice>{error}</Notice>}
        {!data && !error && <Loading />}
        {data && !data.enabled && (
          <Notice tone="info">
            Musik ist noch nicht eingerichtet. Auf dem Server fehlen der Musik-Player und die Zeile CAT_MUSIC_URL
            (Anleitung in docs/music.md).
          </Notice>
        )}
        {data?.enabled && (
          <>
            {!data.reachable && <Notice>Der Musik-Player antwortet nicht. Läuft der Container „music“?</Notice>}
            {data.error && <Notice>{data.error}</Notice>}
            <Player data={data} reload={reload} />
            <Account data={data} reload={reload} />
            <Places data={data} onSave={save} />
            <Amps config={data.config} onSave={save} />
            <OpenhabFiles />
          </>
        )}
      </div>
    </>
  );
}
