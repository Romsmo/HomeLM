import { useState } from "react";
import { type AutomationRow, api } from "../api";
import { useAdmin } from "../data";
import { count } from "../format";
import { Card, Empty, Loading, Notice, PageTitle, Row, Search } from "../ui";
import { useLoad } from "../useLoad";

function status(a: AutomationRow): string {
  if (a.enabled === 0) return "Aus";
  return a.enabled === a.count ? "Aktiv" : `${a.enabled} von ${a.count} aktiv`;
}

export default function Automations() {
  const { connected } = useAdmin();
  const { data, error } = useLoad(api.automations, [connected]);
  const [text, setText] = useState("");
  const [only, setOnly] = useState("");
  const problem = error ?? data?.error;
  const rows = (data?.automations ?? []).filter(
    (a) =>
      a.name.toLowerCase().includes(text.trim().toLowerCase()) &&
      (only === "" || (only === "aktiv" ? a.enabled > 0 : a.enabled < a.count)),
  );
  return (
    <>
      <PageTitle
        title="Automationen"
        intro="Das sind deine Regeln in openHAB. Cat zeigt sie nur an. Ändern, ein- und ausschalten geht in openHAB."
      />
      {problem && <Notice>{problem}</Notice>}
      {!data && !error && <Loading />}
      {data && !data.error && (
        <>
          <div className="mb-3 flex flex-wrap gap-2">
            <Search label="Automation suchen" value={text} onChange={setText} />
            <select aria-label="Status" className="adm-select" value={only} onChange={(e) => setOnly(e.target.value)}>
              <option value="">Alle</option>
              <option value="aktiv">Aktive</option>
              <option value="aus">Ausgeschaltete</option>
            </select>
          </div>
          <Card flush>
            {rows.length === 0 ? (
              <Empty>Keine Automation passt zu dieser Auswahl.</Empty>
            ) : (
              <ul>
                {rows.map((a) => (
                  <Row key={a.name} title={a.name} sub={a.count > 1 ? count(a.count, "Regel", "Regeln") : undefined}>
                    <span className={`adm-tag ${a.enabled ? "!text-[var(--adm-ok)]" : ""}`}>{status(a)}</span>
                  </Row>
                ))}
              </ul>
            )}
          </Card>
        </>
      )}
    </>
  );
}
