import {
  mdiBlindsHorizontal,
  mdiDoor,
  mdiGarage,
  mdiGauge,
  mdiLightbulb,
  mdiLock,
  mdiLockOpenVariant,
  mdiPowerSocketDe,
  mdiThermostat,
} from "@mdi/js";
import { isOn } from "../components/devices/deviceUtils";
import type { DeviceInfo, DeviceType } from "../protocol";

export const TYPE_LABEL: Record<DeviceType, string> = {
  light: "Licht",
  switch: "Schalter",
  dimmer: "Dimmer",
  shutter: "Rollladen",
  thermostat: "Thermostat",
  sensor: "Sensor",
  lock: "Schloss",
  door: "Tür",
  garage: "Garage",
};

export const TYPE_ICON: Record<DeviceType, string> = {
  light: mdiLightbulb,
  switch: mdiPowerSocketDe,
  dimmer: mdiLightbulb,
  shutter: mdiBlindsHorizontal,
  thermostat: mdiThermostat,
  sensor: mdiGauge,
  lock: mdiLock,
  door: mdiDoor,
  garage: mdiGarage,
};

export function deviceIcon(d: DeviceInfo): string {
  if (d.type === "lock" && d.state?.toLowerCase() === "unlocked") return mdiLockOpenVariant;
  return TYPE_ICON[d.type];
}

/** Farbe nur, wenn sie etwas sagt: an, geschlossen, wärmt. Sonst neutral. */
export function deviceTone(d: DeviceInfo): string | undefined {
  if (!d.online || d.state === null) return undefined;
  if (d.type === "thermostat") return "#fb923c";
  if (!isOn(d)) return undefined;
  if (d.type === "shutter") return "var(--adm-cover)";
  return d.type === "switch" ? "var(--adm-accent)" : "var(--adm-on)";
}
