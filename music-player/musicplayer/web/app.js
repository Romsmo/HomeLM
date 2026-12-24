// Webseite des Musik-Players. Ohne Bausystem: Der Server liefert diese Dateien, wie sie sind.

const ECHO = "echo";
const NEW_AMP = { id: "", name: "", host: "", room: "", mode: "auto", start_volume: 25, max_volume: 60 };
const MODES = { auto: "Automatisch (empfohlen)", 1: "AirPlay 1", "1auth": "AirPlay 1 mit Prüfung", 2: "AirPlay 2" };
const KINDS = { songs: "Titel", albums: "Album", playlists: "Playlist", artists: "Künstler", stations: "Station" };
const ICONS = {
  play: "M8 5v14l11-7z",
  pause: "M6 5h4v14H6zM14 5h4v14h-4z",
  next: "M6 6l8.500 6L6 18zM16 6h2v12h-2z",
  previous: "M18 6l-8.500 6L18 18zM6 6h2v12H6z",
};
const app = document.getElementById("app");

// --- Hilfen ---

/** Baut ein Element. Text landet immer als Text im Dokument, nie als HTML. */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key in el && key !== "list") el[key] = value;
    else el.setAttribute(key, value);
  }
  el.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

async function api(method, path, body) {
  let resp;
  try {
    resp = await fetch(`/api/${path}`, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("Der Musik-Player ist gerade nicht erreichbar.");
  }
  const data = await resp.json().catch(() => ({}));
  if (resp.ok) return data;
  if (resp.status === 401) void start();
  throw new Error(data.error ?? `Das hat nicht geklappt (Fehler ${resp.status}).`);
}
const post = (path, body = {}) => api("POST", path, body);

let toastTimer;
function toast(text) {
  document.getElementById("toast").textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (document.getElementById("toast").textContent = ""), 5000);
}

/** Führt etwas aus und sperrt so lange den Knopf. */
async function run(button, action, done) {
  if (button) button.disabled = true;
  try {
    const result = await action();
    if (done) toast(typeof done === "function" ? done(result) : done);
    return result;
  } catch (e) {
    toast(e.message);
    return null;
  } finally {
    if (button) button.disabled = false;
  }
}

const button = (text, action, props = {}) =>
  h("button", { type: "button", onclick: (e) => action(e.currentTarget), ...props }, text);

const field = (label, input, hint) =>
  h("label", {}, label, input, hint && h("span", { className: "muted" }, hint));

// --- Passwort ---

function passwordPage(ready) {
  const input = h("input", { type: "password", required: true, autocomplete: ready ? "current-password" : "new-password" });
  const send = h("button", { className: "main", type: "submit" }, ready ? "Anmelden" : "Passwort festlegen");
  const code = h("input", { type: "text", required: true, autocomplete: "off", autocapitalize: "none" });
  const form = h(
    "form",
    {
      onsubmit: async (e) => {
        e.preventDefault();
        const body = { password: input.value, ...(ready ? {} : { code: code.value }) };
        if (await run(send, () => post(ready ? "sign-in" : "setup", body))) void start();
      },
    },
    !ready && field("Einrichtungscode", code, "Er steht im Log des Containers: docker compose logs musik-player"),
    field("Passwort", input, ready ? null : "Mindestens 10 Zeichen. Es gilt nur für diesen Player, nicht für Apple."),
    send,
  );
  app.replaceChildren(
    h("header", {}, h("h1", {}, "Musik")),
    h("section", {}, h("h2", {}, ready ? "Anmelden" : "Willkommen"), !ready && h("p", {}, "Lege zuerst ein Passwort für diese Seite fest."), form),
  );
  (ready ? input : code).focus();
}

// --- Spieler ---

let config = null;
let playerView = null;

function playerSection() {
  const cover = h("img", { alt: "", hidden: true });
  const title = h("strong");
  const sub = h("span", { className: "muted" });
  const problem = h("p", { className: "bad", role: "alert", hidden: true });
  const act = (action) => (el) => run(el, () => post("control", { action })).then((s) => s && show(s));
  const iconButton = (name, label, action) =>
    h("button", { type: "button", className: "icon", title: label, ariaLabel: label, onclick: (e) => action(e.currentTarget) }, icon(name));
  const back = iconButton("previous", "Vorheriger Titel", act("previous"));
  const toggle = iconButton("play", "Weiterspielen", (el) => act(playing ? "pause" : "play")(el));
  const next = iconButton("next", "Nächster Titel", act("next"));
  const volume = h("input", { type: "range", min: 0, max: 100, onchange: () => run(null, () => post("volume", { volume: volume.valueAsNumber })) });
  const volumeRow = field("Lautstärke", volume);
  const place = h("select", { onchange: () => run(place, () => post("output", { output: place.value })).then((s) => s && show(s)) });
  const placeRow = field("Läuft auf", place);
  let playing = false;

  function show(status) {
    playing = status.playing;
    title.textContent = status.title || "Gerade läuft nichts.";
    sub.textContent = [status.artist, status.album].filter(Boolean).join(", ");
    cover.hidden = !status.artwork;
    if (status.artwork && cover.src !== status.artwork) cover.src = status.artwork;
    problem.hidden = !status.error;
    problem.textContent = status.error ?? "";
    for (const el of [back, toggle, next]) el.disabled = !status.title;
    toggle.replaceChildren(icon(playing ? "pause" : "play"));
    toggle.title = toggle.ariaLabel = playing ? "Pause" : "Weiterspielen";
    volumeRow.hidden = status.volume === null;
    if (status.volume !== null && document.activeElement !== volume) volume.value = status.volume;
    placeRow.hidden = !status.title || status.outputs.length === 0;
    if (document.activeElement !== place) {
      place.replaceChildren(...outputs(status.outputs));
      place.value = status.output;
    }
    accountView?.(status.signed_in);
  }

  const results = h("ul");
  const words = h("input", { type: "search", required: true, maxLength: 120, ariaLabel: "Was möchtest du hören?", placeholder: "Queen, Album Thriller, meine Playlist Sport …" });
  const find = async (el) => {
    if (!words.value.trim()) return;
    const found = await run(el, () => api("GET", `search?term=${encodeURIComponent(words.value)}`));
    if (!found) return;
    const rows = [...found.library, ...found.results].slice(0, 20);
    results.replaceChildren(
      ...rows.map((row) =>
        h(
          "li",
          {},
          h("div", { className: "grow" }, row.title, h("div", { className: "muted" }, [KINDS[row.kind], row.artist].filter(Boolean).join(", "))),
          button("Abspielen", (b) => run(b, () => post("play", { kind: row.kind, id: row.id })).then((s) => s && show(s)), { ariaLabel: `${row.title} abspielen` }),
        ),
      ),
    );
    if (!rows.length) toast("Dazu finde ich nichts.");
  };
  const go = h("button", { type: "submit", className: "main" }, "Abspielen");
  const form = h(
    "form",
    {
      className: "row",
      onsubmit: async (e) => {
        e.preventDefault();
        const status = await run(go, () => post("wish", { text: words.value }), (s) => (s.label ? `Spielt: ${s.label}` : "Musik läuft."));
        if (status) show(status);
      },
    },
    h("div", { className: "grow" }, words),
    go,
    button("Suchen", find),
  );
  playerView = show;
  return h(
    "section",
    { ariaLabel: "Wiedergabe" },
    problem,
    h("div", { className: "now" }, cover, h("div", { className: "grow" }, title, sub)),
    h("div", { className: "row", style: "margin: 0.9rem 0" }, back, toggle, next),
    volumeRow,
    placeRow,
    form,
    results,
  );
}

const outputs = (rows) => [h("option", { value: ECHO }, "Echo"), ...rows.map((a) => h("option", { value: a.id }, a.name))];

// --- Apple ---

let accountView = null;

function accountSection() {
  const box = h("div");
  let shown;
  let open = false;
  const show = (signedIn) => {
    if (open || signedIn === shown) return;
    shown = signedIn;
    const text =
      signedIn === true
        ? "Angemeldet."
        : signedIn === false
          ? "Noch nicht angemeldet."
          : "Der Player schläft gerade. Öffne die Anmeldung, dann siehst du, ob du angemeldet bist.";
    box.replaceChildren(
      h("p", {}, text),
      signedIn === true
        ? button("Abmelden", (el) => run(el, () => post("sign-out"), "Von Apple Music abgemeldet.").then((s) => s && show(s.signed_in)))
        : button("Anmeldung öffnen", openLogin, { className: "main" }),
    );
  };
  const openLogin = async (el) => {
    const status = await run(el, () => post("login/open"));
    if (!status) return;
    if (status.signed_in) return show(true);
    open = true;
    box.replaceChildren(
      loginView((signedIn) => {
        open = false;
        shown = undefined;
        if (signedIn) toast("Bei Apple Music angemeldet.");
        show(signedIn);
      }),
    );
  };
  accountView = show;
  return h("section", {}, h("h2", {}, "Apple Music"), box);
}

/** Bild des Browsers auf dem Server. Klicks und Tasten gehen dorthin, gespeichert wird nichts. */
function loginView(done) {
  const picture = h("img", { alt: "", draggable: false });
  let stopped = false;
  let queue = Promise.resolve();
  // Eine Eingabe nach der anderen, sonst kommen Buchstaben vertauscht an.
  const send = (input) => (queue = queue.then(() => post("login/input", input)).catch((e) => toast(e.message)));
  const close = (signedIn) => {
    if (stopped) return;
    stopped = true;
    URL.revokeObjectURL(picture.src);
    void post("login/close").catch(() => {});
    done(signedIn);
  };
  const load = async () => {
    while (!stopped) {
      const resp = await fetch("/api/login/picture").catch(() => null);
      if (resp?.ok) {
        const old = picture.src;
        picture.src = URL.createObjectURL(await resp.blob());
        if (old) URL.revokeObjectURL(old);
      } else if (resp?.status === 409) return close(null); // nach langer Pause geschlossen
      await new Promise((r) => setTimeout(r, 700));
    }
  };
  const check = async () => {
    while (!stopped) {
      await new Promise((r) => setTimeout(r, 3000));
      const status = await api("GET", "status").catch(() => null);
      if (status?.signed_in) close(true);
    }
  };
  void load();
  void check();

  const click = (e) => {
    const area = picture.getBoundingClientRect();
    if (e.detail === 0 || !area.width || !area.height) return; // Tastatur: keine Stelle im Bild
    const part = (v) => Math.min(1, Math.max(0, v));
    send({ type: "click", x: part((e.clientX - area.left) / area.width), y: part((e.clientY - area.top) / area.height) });
  };
  const named = ["Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"];
  const key = (e) => {
    if (e.ctrlKey || e.metaKey || (e.key === "Tab" && e.shiftKey)) return; // Umschalt+Tab führt hinaus
    if (e.key.length === 1) send({ type: "text", text: e.key });
    else if (named.includes(e.key)) send({ type: "key", key: e.key });
    else return;
    e.preventDefault();
  };
  const text = h("input", { type: "password", autocomplete: "off", autocapitalize: "none", spellcheck: false, maxLength: 500 });
  const reveal = button("Text zeigen", () => {
    text.type = text.type === "password" ? "text" : "password";
    reveal.textContent = text.type === "password" ? "Text zeigen" : "Text verbergen";
  });
  return h(
    "div",
    {},
    h("p", { className: "muted" }, "Das ist Apples eigene Seite im Browser auf deinem Server. Tippe im Bild auf „Anmelden“ und dann in das Feld, das du ausfüllen willst. Passwort und Code werden nicht gespeichert."),
    h("button", { type: "button", className: "picture", ariaLabel: "Apples Anmeldeseite, Klicks und Tasten gehen dorthin", onclick: click, onkeydown: key }, picture),
    h(
      "form",
      {
        autocomplete: "off",
        onsubmit: (e) => {
          e.preventDefault();
          if (text.value) send({ type: "text", text: text.value });
          text.value = "";
        },
      },
      field("Text eintippen", text, "Er landet in dem Feld, das du im Bild angetippt hast."),
      h("div", { className: "row", style: "margin-bottom: 0.6rem" }, h("button", { type: "submit", className: "main" }, "Einfügen"), reveal),
    ),
    h(
      "div",
      { className: "row" },
      button("Eingabetaste", () => send({ type: "key", key: "Enter" })),
      button("Nächstes Feld", () => send({ type: "key", key: "Tab" })),
      button("Zeichen löschen", () => send({ type: "key", key: "Backspace" })),
      button("Hoch", () => send({ type: "scroll", x: 0.5, y: 0.5, dy: -300 })),
      button("Runter", () => send({ type: "scroll", x: 0.5, y: 0.5, dy: 300 })),
      button("Seite neu laden", () => send({ type: "reload" })),
      button("Anmeldung schließen", () => close(null)),
    ),
  );
}

// --- Ausgabe ---

function outputSection() {
  const box = h("div");
  const save = async (next) => {
    config = await api("PUT", "config", { amps: next.amps, default: next.default });
    show();
  };
  const choice = (value, title, sub) =>
    h(
      "label",
      { className: "choice" },
      h("input", {
        type: "radio",
        name: "default",
        checked: config.default === value,
        onchange: () => run(null, () => save({ ...config, default: value }), "Gespeichert.").then(show),
      }),
      h("span", {}, title, h("span", { className: "muted", style: "display: block" }, sub)),
    );
  const drop = (amp) => {
    if (dialogOpen()) return;
    const box = h("dialog", { onclose: () => box.remove() });
    const yes = button("Entfernen", async (el) => {
      const next = { amps: config.amps.filter((a) => a.id !== amp.id), default: config.default === amp.id ? ECHO : config.default };
      await run(el, () => save(next));
      box.close();
    });
    box.append(h("h2", {}, `${amp.name} entfernen?`), h("p", {}, "An der Anlage selbst ändert sich nichts."), h("div", { className: "row" }, yes, button("Abbrechen", () => box.close())));
    document.body.append(box);
    box.showModal();
  };
  function show() {
    box.replaceChildren(
      config.error ? h("p", { className: "bad", role: "alert" }, config.error) : "",
      choice(ECHO, "Auf dem Echo", "Cat schaltet den Ton auf dem Echo ein, mit dem du sprichst. Ohne Cat bleibt der Echo still."),
      ...config.amps.map((a) => choice(a.id, `Auf der Anlage „${a.name}“`, "Der Echo ist dann nur zum Sprechen da.")),
      h(
        "ul",
        {},
        config.amps.map((a) =>
          h(
            "li",
            {},
            h("div", { className: "grow" }, a.name, h("div", { className: "muted" }, `${[a.room, a.host].filter(Boolean).join(", ")}, höchstens ${a.max_volume} %`)),
            button("Bearbeiten", () => ampDialog(a, save), { ariaLabel: `${a.name} bearbeiten` }),
            button("Entfernen", () => drop(a), { ariaLabel: `${a.name} entfernen` }),
          ),
        ),
      ),
      button("Anlage hinzufügen", () => ampDialog(NEW_AMP, save)),
    );
  }
  show();
  return h("section", {}, h("h2", {}, "Wo Musik läuft"), box);
}

const dialogOpen = () => document.querySelector("dialog") !== null;

function ampDialog(amp, save) {
  if (dialogOpen()) return;
  const text = (name, props = {}) => h("input", { name, value: amp[name], ...props });
  const mode = h("select", { name: "mode" }, ...Object.entries(MODES).map(([value, label]) => h("option", { value }, label)));
  mode.value = amp.mode;
  const problem = h("p", { className: "bad", role: "alert", hidden: true });
  const send = h("button", { type: "submit", className: "main" }, "Speichern");
  const box = h("dialog", { onclose: () => box.remove() });
  const form = h(
    "form",
    {
      onsubmit: async (e) => {
        e.preventDefault();
        const row = { ...amp, ...Object.fromEntries(new FormData(form)) };
        row.start_volume = Number(row.start_volume);
        row.max_volume = Number(row.max_volume);
        const amps = amp.id ? config.amps.map((a) => (a.id === amp.id ? row : a)) : [...config.amps, row];
        send.disabled = true;
        try {
          await save({ ...config, amps });
          box.close();
        } catch (error) {
          problem.hidden = false;
          problem.textContent = error.message;
        }
        send.disabled = false;
      },
    },
    h("h2", {}, amp.id ? `${amp.name} bearbeiten` : "Anlage hinzufügen"),
    problem,
    field("Name", text("name", { required: true, maxLength: 40 }), "So nennst du sie auch beim Sprechen, zum Beispiel „auf der Yamaha“."),
    field("Adresse im Heimnetz", text("host", { required: true, placeholder: "192.168.1.31" }), "Gib der Anlage im Router eine feste Adresse."),
    field("Raum", text("room", { maxLength: 60 })),
    h(
      "div",
      { className: "pair" },
      field("Startlautstärke in %", text("start_volume", { type: "number", required: true, min: 1, max: 100 }), "Gilt, wenn die Anlage vorher aus war."),
      field("Höchste Lautstärke in %", text("max_volume", { type: "number", required: true, min: 1, max: 100 }), "Lauter wird es von hier aus nie."),
    ),
    field("Verbindung", mode, "Nur ändern, wenn „Automatisch“ keinen Ton bringt."),
    h("div", { className: "row" }, send, button("Abbrechen", () => box.close())),
  );
  box.append(form);
  document.body.append(box);
  box.showModal();
}

// --- Cat und openHAB ---

function connectionSection() {
  const box = h("div");
  const part = (title, hint, files) =>
    h("details", {}, h("summary", {}, title), h("p", { className: "muted" }, hint), ...files.flatMap(([name, content]) => [h("code", {}, name), h("pre", {}, content)]));
  const show = async (el) => {
    const c = await run(el, () => api("GET", "connections"));
    if (!c) return;
    box.replaceChildren(
      part("openHAB", "Zwei Dateien, dann erscheint der Player in openHAB. Nötig ist nur das HTTP-Binding.", [
        ["conf/things/musikplayer.things", c.things],
        ["conf/items/musikplayer.items", c.items],
      ]),
      part("Cat", "Diese Zeilen gehören in die .env von Cat. Dann geht „Spiel Queen“.", [[".env", c.cat]]),
    );
  };
  box.append(h("p", {}, "Der Player läuft für sich. Cat und openHAB können ihn fernsteuern. Die Angaben dafür enthalten Zugangsdaten."), button("Angaben anzeigen", show));
  return h("section", {}, h("h2", {}, "Fernsteuern"), box);
}

// --- Start ---

let timer;
async function poll() {
  const status = await api("GET", "status").catch(() => null);
  if (status) playerView?.(status);
  if (playerView) timer = setTimeout(poll, document.hidden ? 15000 : 3000);
}

async function start() {
  clearTimeout(timer);
  playerView = accountView = null;
  try {
    const session = await api("GET", "session");
    if (!session.signed_in) return passwordPage(session.ready);
    config = await api("GET", "config");
  } catch (e) {
    app.replaceChildren(h("p", { role: "alert" }, e.message), button("Noch einmal", () => void start()));
    return;
  }
  app.replaceChildren(
    h("header", {}, h("h1", {}, "Musik"), button("Abmelden", (el) => run(el, () => post("leave")).then(start))),
    playerSection(),
    accountSection(),
    outputSection(),
    connectionSection(),
  );
  accountView(null);
  void poll();
}
void start();
