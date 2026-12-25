import { mdiRestart } from "@mdi/js";
import { useState } from "react";
import SystemWidget from "../../components/widgets/SystemWidget";
import { api } from "../api";
import { message, useAdmin } from "../data";
import { ago } from "../format";
import { Button, Card, Dialog, Loading, Notice, PageTitle, Row } from "../ui";

const PLUGIN: Record<string, string> = {
  system: "Systemwerte",
  weather: "Wetter",
  openhab: "openHAB",
  homeassistant: "Home Assistant",
};

function State({ ok, children }: { ok: boolean | null; children: string }) {
  const color = ok === null ? "" : ok ? "!text-[var(--adm-ok)]" : "!text-[var(--adm-bad)]";
  return <span className={`adm-tag ${color}`}>{children}</span>;
}

export default function System() {
  const { overview: o, overviewError, system, toast } = useAdmin();
  const [asking, setAsking] = useState(false);
  const [restarting, setRestarting] = useState(false);

  const restart = async () => {
    setAsking(false);
    setRestarting(true);
    try {
      await api.restart();
      toast("Cat startet neu. Das dauert meist unter einer Minute.");
    } catch (e) {
      toast(message(e), "error");
    }
    setRestarting(false);
  };

  return (
    <>
      <PageTitle title="System">
        {o?.restart.available && (
          <Button icon={mdiRestart} disabled={restarting} onClick={() => setAsking(true)}>
            Cat neu starten
          </Button>
        )}
      </PageTitle>
      <div className="grid gap-4">
        {overviewError && <Notice>{overviewError}</Notice>}
        {o?.problems.map((p) => <Notice key={p}>{p}</Notice>)}
        {!o && !overviewError && <Loading />}
        {o && (
          <div className="grid items-start gap-4 lg:grid-cols-2">
            <Card title="Dienste" flush>
              <ul>
                <Row title="Cat" sub={`Version ${o.version}, gestartet ${ago(o.started_at)}`}>
                  <State ok>Läuft</State>
                </Row>
                <Row title="Sprachmodell" sub={o.model.name}>
                  {o.model.offline ? <State ok={null}>Ersatzmodell</State> : null}
                </Row>
                <Row title="Sprache" sub={o.voice.error ?? "Spracherkennung und Stimme"}>
                  {!o.voice.enabled ? (
                    <State ok={null}>Aus</State>
                  ) : o.voice.error ? (
                    <State ok={false}>Fehler</State>
                  ) : o.voice.ready ? (
                    <State ok>Bereit</State>
                  ) : (
                    <State ok={null}>Lädt</State>
                  )}
                </Row>
                <Row
                  title="Claude"
                  sub={o.claude.blocked ?? (o.claude.enabled ? `Heute ${o.claude.used} von ${o.claude.limit} Fragen` : undefined)}
                >
                  <State ok={o.claude.enabled ? !o.claude.blocked : null}>
                    {!o.claude.enabled ? "Aus" : o.claude.blocked ? "Pausiert" : "Bereit"}
                  </State>
                </Row>
                <Row title="Zugriff" sub="Ob Cat Anfragen aus dem Internet abweist">
                  <State ok={o.lan_only}>{o.lan_only ? "Nur Heimnetz" : "Nicht eingeschränkt"}</State>
                </Row>
              </ul>
            </Card>
            {system && (
              <div className="min-h-[14rem]">
                <SystemWidget widget={system} />
              </div>
            )}
            <Card title="Erweiterungen" flush>
              <ul>
                {o.plugins.map((p) => (
                  <Row key={p.name} title={PLUGIN[p.name] ?? p.name}>
                    <State ok={p.enabled ? p.running : null}>
                      {!p.enabled ? "Aus" : p.running ? "Läuft" : "Nicht gestartet"}
                    </State>
                  </Row>
                ))}
                {o.pending_plugins.map((name) => (
                  <Row key={`p-${name}`} title={name} sub="Vorschlag von Cat, noch nicht aktiv. Prüfen und freigeben geht nur auf dem Server.">
                    <State ok={null}>Wartet</State>
                  </Row>
                ))}
              </ul>
            </Card>
            <Card title="Geheimnisse in der .env" flush>
              <ul>
                {o.secrets.map((s) => (
                  <Row key={s.name} title={<span className="font-mono text-sm">{s.name}</span>}>
                    <State ok={s.set ? true : null}>{s.set ? "Gesetzt" : "Nicht gesetzt"}</State>
                  </Row>
                ))}
              </ul>
            </Card>
          </div>
        )}
      </div>
      {asking && (
        <Dialog
          title="Cat neu starten?"
          onClose={() => setAsking(false)}
          onSubmit={() => void restart()}
          footer={
            <>
              <Button onClick={() => setAsking(false)}>Abbrechen</Button>
              <Button type="submit" tone="primary">
                Neu starten
              </Button>
            </>
          }
        >
          <p>
            Chat, Sprache und Satelliten sind kurz weg und verbinden sich danach von selbst. openHAB und die anderen
            Dienste laufen weiter.
          </p>
        </Dialog>
      )}
    </>
  );
}
