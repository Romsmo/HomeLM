import type { ReactNode } from "react";
import type { WidgetState } from "../../state/store";
import { HudPanel as WidgetCard } from "../hud/Hud";
import ListsWidget from "./ListsWidget";
import MusicWidget from "./MusicWidget";
import SystemWidget from "./SystemWidget";
import TimersWidget from "./TimersWidget";
import UptimeWidget from "./UptimeWidget";
import WeatherWidget from "./WeatherWidget";

/** Wählt die Darstellung nach `kind`; unbekannte Arten zeigen Status und Fehler. */
export function renderWidget(widget: WidgetState, onRefresh: (id: string) => void): ReactNode {
  switch (widget.kind) {
    case "system":
      return <SystemWidget widget={widget} />;
    case "uptime":
      return <UptimeWidget widget={widget} />;
    case "weather":
      return <WeatherWidget widget={widget} onRefresh={() => onRefresh(widget.id)} />;
    case "timers":
      return <TimersWidget widget={widget} />;
    case "lists":
      return <ListsWidget widget={widget} />;
    case "music":
      return <MusicWidget widget={widget} />;
    default:
      return (
        <WidgetCard title={widget.title}>
          <p className={widget.status === "error" ? "text-sm text-rose-400" : "text-sm text-cyan-200/60"}>
            {widget.status === "error" ? (widget.error ?? "Fehler") : widget.status === "loading" ? "Lade …" : "OK"}
          </p>
        </WidgetCard>
      );
  }
}
