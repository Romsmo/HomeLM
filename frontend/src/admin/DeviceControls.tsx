import {
  mdiArrowDown,
  mdiArrowUp,
  mdiLock,
  mdiLockOpenVariant,
  mdiMinus,
  mdiPlus,
  mdiStop,
} from "@mdi/js";
import { useState } from "react";
import { isOn, nextSetpoint } from "../components/devices/deviceUtils";
import type { AdminDevice } from "./api";
import { Button, Switch } from "./ui";

function Slider({ device, onCommand }: { device: AdminDevice; onCommand: (c: string) => void }) {
  const [draft, setDraft] = useState<number | null>(null);
  const current = Number(device.state);
  const value = draft ?? (Number.isFinite(current) ? current : 0);
  const commit = () => {
    if (draft !== null) onCommand(String(draft));
    setDraft(null);
  };
  return (
    <input
      type="range"
      min={0}
      max={100}
      step={5}
      value={value}
      aria-label={`${device.name} Helligkeit`}
      onChange={(e) => setDraft(Number(e.target.value))}
      onPointerUp={commit}
      onKeyUp={commit}
      onBlur={commit}
      className="h-9 min-w-0 flex-1 accent-amber-400"
    />
  );
}

/** Bedienung passend zum Gerätetyp. Nichts, wenn Cat das Gerät nicht schalten darf. */
export default function DeviceControls({
  device,
  onCommand,
  compact,
}: {
  device: AdminDevice;
  onCommand: (command: string) => void;
  /** In Tabellen: ohne Schieberegler. */
  compact?: boolean;
}) {
  if (!device.controllable || !device.online) return null;
  const n = device.name;
  const button = (command: string, icon: string, what: string) => (
    <Button key={command} icon={icon} label={`${n} ${what}`} onClick={() => onCommand(command)} />
  );
  switch (device.type) {
    case "light":
    case "switch":
    case "dimmer": {
      const on = isOn(device);
      return (
        <div className="flex min-w-0 items-center justify-end gap-3">
          {device.type === "dimmer" && !compact && <Slider device={device} onCommand={onCommand} />}
          <Switch
            on={on}
            label={`${n} ${on ? "ausschalten" : "einschalten"}`}
            onChange={(next) => onCommand(next ? "on" : "off")}
          />
        </div>
      );
    }
    case "shutter":
      return (
        <div className="flex justify-end gap-1.5">
          {button("up", mdiArrowUp, "hochfahren")}
          {button("stop", mdiStop, "anhalten")}
          {button("down", mdiArrowDown, "herunterfahren")}
        </div>
      );
    case "thermostat": {
      const step = (delta: number, icon: string, what: string) => {
        const next = nextSetpoint(device, delta);
        return (
          <Button
            icon={icon}
            label={`${n} ${what}`}
            disabled={next === null}
            onClick={() => next !== null && onCommand(String(next))}
          />
        );
      };
      return (
        <div className="flex justify-end gap-1.5">
          {step(-0.5, mdiMinus, "kälter")}
          {step(0.5, mdiPlus, "wärmer")}
        </div>
      );
    }
    case "lock":
      return (
        <div className="flex justify-end gap-1.5">
          {button("lock", mdiLock, "verriegeln")}
          {button("unlock", mdiLockOpenVariant, "entriegeln")}
        </div>
      );
    case "door":
    case "garage":
      return (
        <div className="flex justify-end gap-1.5">
          <Button label={`${n} öffnen`} onClick={() => onCommand("open")}>
            Öffnen
          </Button>
          <Button label={`${n} schließen`} onClick={() => onCommand("close")}>
            Schließen
          </Button>
        </div>
      );
    default:
      return null;
  }
}
