"""Aufnahmeseite von wakesmith 0.4.17: aufnehmen, solange die Taste gedrückt ist.

Aufruf: python wakesmith_hold_to_talk.py <Pfad zu wakesmith/web/index.html>
Das Original bleibt als index.html.orig liegen. wakesmith steht unter PolyForm Noncommercial
(github.com/HuskerMinion/wakesmith), diese Anpassung ist nur für den privaten Gebrauch.
"""

import shutil
import sys
from pathlib import Path

page = Path(sys.argv[1])
s = page.read_text(encoding="utf-8")
backup = page.with_name("index.html.orig")
if "holdMic" in s:  # frühere Fassung: vom Original aus neu umbauen
    s = backup.read_text(encoding="utf-8")

def sub(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:70])
    s = s.replace(old, new)

sub("const lastSpeaker = { get()", '''// Push to talk: the mic stays open while the page is used, so a press starts at once (with 0.35 s kept
// from before it) and a release ends the take. Closed again after a minute without a take.
const holdMic = { ctx: null, stream: null, ring: [], take: null, onLevel: null, idle: 0,
  async open() {
    if (this.ctx) return;
    const raw = { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 };
    let stream = await navigator.mediaDevices.getUserMedia({ audio: raw });
    // Windows may hand out a silent virtual device: take the FIFINE when it is there
    const want = (await navigator.mediaDevices.enumerateDevices()).find(d => d.kind === "audioinput" && /fifine/i.test(d.label));
    if (want && !/fifine/i.test(stream.getAudioTracks()[0].label)) {
      stream.getTracks().forEach(t => t.stop());
      stream = await navigator.mediaDevices.getUserMedia({ audio: { ...raw, deviceId: { exact: want.deviceId } } });
    }
    this.label = stream.getAudioTracks()[0].label || "unbekannt";
    const ctx = new AudioContext(), url = URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" }));
    try { await ctx.audioWorklet.addModule(url); } catch (e) { stream.getTracks().forEach(t => t.stop()); ctx.close(); throw e; } finally { URL.revokeObjectURL(url); }
    const node = new AudioWorkletNode(ctx, "tap"); ctx.createMediaStreamSource(stream).connect(node);
    await ctx.resume(); this.ctx = ctx; this.stream = stream; this.ring = []; let kept = 0, acc = 0, accN = 0;
    node.port.onmessage = e => {
      const c = e.data; for (const x of c) acc += x * x; accN += c.length;
      if (accN >= ctx.sampleRate * 0.03) { this.onLevel?.(Math.sqrt(acc / accN)); acc = accN = 0; }
      if (this.take) { this.take.push(c); return; }
      this.ring.push(c); kept = this.ring.reduce((a, r) => a + r.length, 0);
      while (kept - this.ring[0].length > ctx.sampleRate * 0.35) kept -= this.ring.shift().length;
    };
  },
  start() { clearTimeout(this.idle); this.take = this.ring; this.ring = []; },
  async stop() {  // a short tail, then the take as 16 kHz audio
    await new Promise(r => setTimeout(r, 200));
    const chunks = this.take || [], rate = this.ctx.sampleRate; this.take = null;
    this.idle = setTimeout(() => this.close(), 60000);
    return to16k(chunks, rate);
  },
  close() { clearTimeout(this.idle); this.stream?.getTracks().forEach(t => t.stop()); this.ctx?.close(); this.ctx = this.stream = this.take = null; },
};
window.addEventListener("hashchange", () => holdMic.close());

const PROMPTS_DE = ["nah am Mikrofon, ganz normal", "quer durchs Zimmer, normal", "von der Tür aus, etwas lauter",
  "nah, leise", "quer durchs Zimmer, mit Fernseher oder Musik", "nah, schnell", "aus dem Nebenzimmer, gerufen",
  "nah, langsam", "vom Mikrofon weggedreht", "mit Geräuschen im Hintergrund (Wasser, Lüfter)"];
const lastSpeaker = { get()''')

sub('${n % 4 === 0 ? " · kept aside to test" : ""}</div>', '</div>')
sub('margin:0">Take ${n}', 'margin:0" id="takeno">Aufnahme ${n}')
sub('''head)">Say "${esc(p.phrase)}" ${esc(prompt)}.</div>''', '''head)" id="saywhat">Sag "${esc(p.phrase)}": ${esc(PROMPTS_DE[(n - 1) % PROMPTS.length])}.</div>''')
sub(", prompt = PROMPTS[(n - 1) % PROMPTS.length];\n    return", ";\n    return")
sub("Press the microphone, then say it once. It stops by itself when you finish.", "Mikrofon oder Leertaste gedrückt halten, einmal sprechen, loslassen. Du kannst sofort weitermachen.")
sub('aria-label="Start recording">', 'aria-label="Zum Aufnehmen gedrückt halten" style="touch-action:none;user-select:none">')

sub("  const foldersPane = () =>", '''  // push to talk; saving runs behind it, one take after another, so the next press never waits
  let holding = false, released = false, down = false, waiting = 0, saving = Promise.resolve();
  const nextPrompt = () => {
    const n = rec.pos.takes.length + 1 + waiting; if (!$("#saywhat")) return;
    $("#takeno").textContent = `Aufnahme ${n}`; $("#saywhat").textContent = `Sag "${p.phrase}": ${PROMPTS_DE[(n - 1) % PROMPTS.length]}.`;
  };
  const hint = (t, bad = false) => { const el = $("#rechint"); if (el) { el.textContent = holdMic.label ? `${t} (Mikrofon: ${holdMic.label})` : t; el.style.cssText = bad ? "color:#ff6b6b;font-size:18px;font-weight:600" : ""; } };
  const holdDown = async () => {
    down = true; if (holding || busy) return; holding = busy = true; released = false; err();
    try {
      holdMic.onLevel = r => meter(r);
      if (!holdMic.ctx) {
        hint("Mikrofon wird geöffnet…"); await holdMic.open(); await new Promise(r => setTimeout(r, 400));
        if (released) { hint("Das Mikrofon ist bereit. Jetzt gedrückt halten und sprechen."); return; }
      }
      holdMic.start(); $("#mic")?.classList.add("on"); hint("Aufnahme läuft, jetzt sprechen…");
      const t0 = Date.now(); while (!released && Date.now() - t0 < 8000) await new Promise(r => setTimeout(r, 20));
      const long = Date.now() - t0 >= 350, audio = await holdMic.stop();
      if (!long) { hint("Zu kurz: gedrückt halten, bis du fertig gesprochen hast.", true); return; }
      let peak = 0; for (const x of audio) peak = Math.max(peak, Math.abs(x));
      if (peak < 0.006) { hint("NICHT gespeichert, es war nichts zu hören. Ist das richtige Mikrofon gewählt und eingeschaltet?", true); return; }
      const n = rec.pos.takes.length + 1 + waiting; waiting++;
      hint(peak > 0.99 ? "Gespeichert, aber übersteuert: etwas weiter weg vom Mikrofon." : "Gespeichert. Gleich die nächste.");
      saving = saving.then(async () => {
        try { await upload("pos", audio, PROMPTS[(n - 1) % PROMPTS.length], n % 4 === 0); await load(); }
        catch (e) { err(`Nicht gespeichert: ${e.message}`); }
        finally { waiting--; if ($("#takes")) { sofar(); drawTakes(); nextPrompt(); } }
      });
      nextPrompt();
    } catch (e) { hint(""); err(e.name === "NotAllowedError" ? "Der Browser hat das Mikrofon gesperrt: für diese Seite erlauben und noch einmal drücken." : e.message); }
    finally { holding = busy = false; $("#mic")?.classList.remove("on"); }
    if (down && released) holdDown();  // pressed again while the last take was being cut
  };
  const holdUp = () => { released = true; down = false; };
  const holdPage = location.hash, typing = e => /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
  const keyDown = e => { if (e.code === "Space" && $("#mic") && !typing(e)) { e.preventDefault(); if (!e.repeat) holdDown(); } };
  const keyUp = e => { if (e.code === "Space" && $("#mic") && !typing(e)) { e.preventDefault(); holdUp(); } };
  const holdEvents = [["keydown", keyDown], ["keyup", keyUp], ["pointerup", holdUp], ["pointercancel", holdUp]];
  holdEvents.forEach(([k, f]) => document.addEventListener(k, f)); window.addEventListener("blur", holdUp);
  window.addEventListener("hashchange", function off() { if (location.hash === holdPage) return; holdUp();
    holdEvents.forEach(([k, f]) => document.removeEventListener(k, f)); window.removeEventListener("blur", holdUp); window.removeEventListener("hashchange", off); });

  const foldersPane = () =>''')
sub('if ($("#mic")) $("#mic").onclick = () => take("pos");',
    'if ($("#mic")) { $("#mic").onpointerdown = e => { if (e.button === 0) holdDown(); }; $("#mic").oncontextmenu = e => e.preventDefault(); }')

if not backup.exists():
    shutil.copy2(page, backup)
page.write_text(s, encoding="utf-8")
print("umgebaut, Original:", backup)
