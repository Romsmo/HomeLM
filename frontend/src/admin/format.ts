/** "vor 5 Minuten" für Zeitpunkte in Sekunden seit 1970. */
export function ago(ts: number, now = Date.now()): string {
  const s = Math.max(0, now / 1000 - ts);
  if (s < 60) return "gerade eben";
  const steps: [number, string, string][] = [
    [86400, "Tag", "Tagen"],
    [3600, "Stunde", "Stunden"],
    [60, "Minute", "Minuten"],
  ];
  for (const [size, one, many] of steps) {
    const n = Math.floor(s / size);
    if (n >= 1) return `vor ${n} ${n === 1 ? one : many}`;
  }
  return "gerade eben";
}

export function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Deutsche Zahleneingabe: "2,5" und "2.5" sind beide richtig. */
export function parseNumber(text: string): number | null {
  const clean = text.trim().replace(",", ".");
  if (!/^-?\d+(\.\d+)?$/.test(clean)) return null;
  return Number(clean);
}

export function showNumber(value: number): string {
  return String(value).replace(".", ",");
}
