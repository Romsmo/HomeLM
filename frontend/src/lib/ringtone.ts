const PATTERN_S = 1.6;
const MAX_MS = 120_000;

/** Zweiton-Klingeln, bis die zurückgegebene Funktion aufgerufen wird. Ohne Ton-Freigabe des Browsers bleibt es still. */
export function startRinging(): () => void {
  if (typeof AudioContext === "undefined") return () => {};
  const context = new AudioContext();
  void context.resume().catch(() => {});

  const beep = (at: number, frequency: number) => {
    const tone = context.createOscillator();
    const volume = context.createGain();
    tone.frequency.value = frequency;
    volume.gain.setValueAtTime(0, at);
    volume.gain.linearRampToValueAtTime(0.25, at + 0.02);
    volume.gain.exponentialRampToValueAtTime(0.001, at + 0.35);
    tone.connect(volume).connect(context.destination);
    tone.start(at);
    tone.stop(at + 0.4);
  };
  const ring = () => {
    const now = context.currentTime;
    [880, 1175, 880, 1175].forEach((frequency, i) => beep(now + i * 0.2, frequency));
  };

  ring();
  const timer = setInterval(ring, PATTERN_S * 1000);
  const limit = setTimeout(() => clearInterval(timer), MAX_MS);
  return () => {
    clearInterval(timer);
    clearTimeout(limit);
    void context.close().catch(() => {});
  };
}
