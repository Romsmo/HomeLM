import { mdiAccountVoice, mdiContentCopy, mdiPencil, mdiPlus } from "@mdi/js";
import { useEffect, useState } from "react";
import { type SatelliteRow, api } from "../api";
import { message, useAdmin } from "../data";
import { ago } from "../format";
import { Button, Card, Dialog, Empty, Icon, Labeled, Notice, PageTitle, RoomInput, Row } from "../ui";
import { Announce, EchoDots } from "./EchoDots";

const POLL_MS = 5000;

function voiceUrl(): string {
  return `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}/ws/voice`;
}

export function configFor(token: string, id: string, room: string): string {
  // JSON-Zeichenketten sind gültiges YAML, so stören Sonderzeichen im Raumnamen nicht.
  const q = JSON.stringify;
  return [`server_url: ${q(voiceUrl())}`, `token: ${q(token)}`, `device_id: ${q(id)}`, `room: ${q(room)}`].join("\n");
}

function TokenDialog({ id, room, token, onClose }: { id: string; room: string; token: string; onClose: () => void }) {
  const { toast } = useAdmin();
  const config = configFor(token, id, room);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(config);
      toast("Kopiert.");
    } catch {
      // Die Zwischenablage gibt es nur auf https-Seiten.
      toast("Kopieren geht hier nicht. Bitte den Text markieren.", "error");
    }
  };
  return (
    <Dialog
      title="Zugang für den Satelliten"
      onClose={onClose}
      footer={
        <>
          <Button icon={mdiContentCopy} onClick={() => void copy()}>
            Kopieren
          </Button>
          <Button tone="primary" onClick={onClose}>
            Ich habe ihn gespeichert
          </Button>
        </>
      }
    >
      <Notice tone="info">Das Token siehst du nur dieses eine Mal. Cat speichert es nicht im Klartext.</Notice>
      <p className="text-sm">
        Trage das auf dem Raspberry Pi in <code>/etc/cat-satellite/config.yaml</code> ein und starte den Dienst
        neu.
      </p>
      <pre className="rounded-lg bg-[var(--adm-bg)] p-3 text-sm break-all whitespace-pre-wrap select-all">{config}</pre>
    </Dialog>
  );
}

function EditDialog({
  satellite,
  onClose,
  onToken,
}: {
  satellite: SatelliteRow | null;
  onClose: () => void;
  onToken: (t: { id: string; room: string; token: string }) => void;
}) {
  const { rooms, reloadSatellites, toast } = useAdmin();
  const [name, setName] = useState(satellite?.name ?? "");
  const [room, setRoom] = useState(satellite?.room ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sure, setSure] = useState<"token" | "delete" | null>(null);

  const run = async (act: () => Promise<void>) => {
    setBusy(true);
    try {
      await act();
      await reloadSatellites();
      onClose();
    } catch (e) {
      setError(message(e));
      setBusy(false);
      setSure(null);
    }
  };
  const save = () =>
    run(async () => {
      const body = { name: name.trim(), room: room.trim(), kind: satellite?.kind ?? "pi" };
      if (satellite) {
        await api.saveSatellite(satellite.id, body);
        toast("Satellit gespeichert.");
      } else {
        onToken({ ...(await api.createSatellite(body)), room: body.room });
      }
    });

  return (
    <Dialog
      title={satellite ? satellite.name : "Satellit hinzufügen"}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose}>Abbrechen</Button>
          <Button type="submit" tone="primary" disabled={busy || !name.trim() || !room.trim()}>
            {satellite ? "Speichern" : "Hinzufügen"}
          </Button>
        </>
      }
    >
      {error && <Notice>{error}</Notice>}
      <Labeled label="Name">
        <input className="adm-input" required maxLength={60} value={name} onChange={(e) => setName(e.target.value)} />
      </Labeled>
      <Labeled label="Raum" hint="„Licht an“ schaltet das Licht in diesem Raum.">
        <RoomInput value={room} onChange={setRoom} rooms={rooms} />
      </Labeled>
      {satellite && (
        <div className="grid gap-2 border-t border-[var(--adm-line)] pt-4">
          <div className="flex flex-wrap gap-2">
            <Button disabled={busy} onClick={() => setSure("token")}>
              Neues Token erzeugen
            </Button>
            <Button tone="danger" disabled={busy} onClick={() => setSure("delete")}>
              Entfernen
            </Button>
          </div>
          {sure && (
            <Notice>
              <div className="grid gap-2">
                <span>
                  {sure === "token"
                    ? "Das alte Token gilt dann sofort nicht mehr. Der Satellit meldet sich erst wieder an, wenn du das neue eingetragen hast."
                    : "Der Satellit wird getrennt und kann sich nicht mehr anmelden."}
                </span>
                <div>
                  <Button
                    tone="danger"
                    disabled={busy}
                    onClick={() =>
                      void run(async () => {
                        if (sure === "token") onToken({ ...(await api.rotateToken(satellite.id)), room: satellite.room });
                        else {
                          await api.deleteSatellite(satellite.id);
                          toast("Satellit entfernt.");
                        }
                      })
                    }
                  >
                    {sure === "token" ? "Token ersetzen" : "Satellit entfernen"}
                  </Button>
                </div>
              </div>
            </Notice>
          )}
        </div>
      )}
    </Dialog>
  );
}

function when(s: SatelliteRow): string {
  if (s.connected) return s.since ? `verbunden ${ago(s.since)}` : "verbunden";
  return s.last_seen ? `zuletzt da ${ago(s.last_seen)}` : "seit dem Start von Cat nicht verbunden";
}

export default function Satellites() {
  const { satellites, satelliteError, overview, reloadSatellites, reloadEchoDots } = useAdmin();
  // Satelliten verbinden sich von selbst: Der Stand soll ohne Neuladen der Seite stimmen.
  useEffect(() => {
    const id = setInterval(() => void Promise.all([reloadSatellites(), reloadEchoDots()]), POLL_MS);
    return () => clearInterval(id);
  }, [reloadSatellites, reloadEchoDots]);
  // null: nichts offen, "new": anlegen
  const [editing, setEditing] = useState<SatelliteRow | "new" | null>(null);
  const [token, setToken] = useState<{ id: string; room: string; token: string } | null>(null);
  const [speaking, setSpeaking] = useState<SatelliteRow | null>(null);

  return (
    <>
      <PageTitle title="Satelliten" intro="Mikrofone und Lautsprecher in den Räumen, über die du mit Cat sprichst." />
      <div className="grid gap-4">
        {satelliteError && <Notice>{satelliteError}</Notice>}
        {overview && !overview.voice.enabled && (
          <Notice tone="info">
            Die Sprachfunktion ist aus. Satelliten können sich erst verbinden, wenn du sie unter Einstellungen
            einschaltest.
          </Notice>
        )}
        <EchoDots />
        <Card
          title="Raspberry Pi und andere"
          flush
          action={
            <Button icon={mdiPlus} onClick={() => setEditing("new")}>
              Hinzufügen
            </Button>
          }
        >
          {satellites.length === 0 ? (
            <Empty>Noch kein Satellit. Beim Hinzufügen bekommst du ein Token für das Gerät.</Empty>
          ) : (
            <ul>
              {satellites.map((s) => (
                <Row
                  key={s.id}
                  icon={
                    <span
                      className="adm-badge"
                      style={{ "--tone": s.connected ? "var(--adm-ok)" : undefined } as React.CSSProperties}
                    >
                      <Icon path={mdiAccountVoice} />
                    </span>
                  }
                  title={<span className="font-medium">{s.name}</span>}
                  sub={`${s.room}, ${when(s)}`}
                >
                  {s.connected && <Button onClick={() => setSpeaking(s)}>Durchsage</Button>}
                  <Button icon={mdiPencil} label={`${s.name} bearbeiten`} onClick={() => setEditing(s)} />
                </Row>
              ))}
            </ul>
          )}
        </Card>
      </div>
      {editing && (
        <EditDialog
          satellite={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onToken={setToken}
        />
      )}
      {token && <TokenDialog {...token} onClose={() => setToken(null)} />}
      {speaking && (
        <Announce name={speaking.name} send={(t) => api.announce(speaking.id, t)} onClose={() => setSpeaking(null)} />
      )}
    </>
  );
}
