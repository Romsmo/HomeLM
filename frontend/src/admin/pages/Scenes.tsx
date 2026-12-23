import { mdiPlay } from "@mdi/js";
import { useState } from "react";
import { type SceneRow, api } from "../api";
import { message, useAdmin } from "../data";
import { Button, Card, Empty, Loading, Notice, PageTitle, Row } from "../ui";
import { useLoad } from "../useLoad";

export default function Scenes() {
  const { connected, toast, overview } = useAdmin();
  const { data, error } = useLoad(api.scenes, [connected]);
  const [running, setRunning] = useState<string | null>(null);
  const areas = new Map<string, SceneRow[]>();
  for (const s of data ?? []) areas.set(s.area, [...(areas.get(s.area) ?? []), s]);
  const allowed = overview?.devices.control === "full";

  const start = async (scene: SceneRow) => {
    setRunning(scene.trigger);
    try {
      toast((await api.startScene(scene.trigger)).message);
    } catch (e) {
      toast(message(e), "error");
    }
    setRunning(null);
  };

  return (
    <>
      <PageTitle
        title="Szenarien"
        intro="Cat findet diese Szenarien in openHAB. Anlegen und ändern kannst du sie dort, starten auch hier oder mit „Mach Gemalter Himmel an“."
      />
      <div className="grid gap-4">
        {error && <Notice>{error}</Notice>}
        {!data && !error && <Loading />}
        {data && overview && !allowed && data.length > 0 && (
          <Notice tone="info">Zum Starten muss die Gerätesteuerung auf „Alle freigegebenen Geräte“ stehen.</Notice>
        )}
        {data?.length === 0 && (
          <Card>
            <Empty>
              Keine Szenarien gefunden. Cat erkennt sie an einem Text-Item „Bereich Szenario 1 Name“ und einem
              Schalter zum Wiederherstellen.
            </Empty>
          </Card>
        )}
        {[...areas].map(([area, rows]) => (
          <Card key={area} title={area} flush>
            <ul>
              {rows.map((s) => (
                <Row key={s.trigger} title={s.name} sub={`Szenario ${s.number}`}>
                  <Button
                    icon={mdiPlay}
                    label={`${s.name} starten`}
                    disabled={!allowed || running !== null}
                    onClick={() => void start(s)}
                  >
                    {running === s.trigger ? "Startet …" : "Starten"}
                  </Button>
                </Row>
              ))}
            </ul>
          </Card>
        ))}
      </div>
    </>
  );
}
