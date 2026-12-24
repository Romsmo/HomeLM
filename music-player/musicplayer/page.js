// Läuft in der Seite music.apple.com und bedient deren eigenes MusicKit (Apples Schnittstelle für
// Webseiten). Aufruf: (dieser Ausdruck)(befehl, argumente). Tokens verlassen die Seite nicht.
(async (command, args) => {
  const kit = window.MusicKit;
  let mk;
  try {
    mk = kit && kit.getInstance();
  } catch {
    mk = undefined;
  }
  if (!mk) return { ready: false };
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  const states = { ...kit.PlaybackStates };
  const stateName = () => String(states[mk.playbackState] ?? mk.playbackState);
  const art = (a) => (a && a.url ? a.url.replace("{w}", "600").replace("{h}", "600").replace("{f}", "jpg") : "");
  const now = () => {
    const item = mk.nowPlayingItem;
    const at = (item && item.attributes) || {};
    return {
      ready: true,
      signed_in: Boolean(mk.isAuthorized),
      state: stateName(),
      title: (item && item.title) || at.name || "",
      artist: (item && item.artistName) || at.artistName || "",
      album: (item && item.albumName) || at.albumName || "",
      artwork: art(at.artwork) || (item && item.artworkURL) || "",
      position: mk.currentPlaybackTime || 0,
      duration: mk.currentPlaybackDuration || 0,
      shuffle: mk.shuffleMode === 1,
      repeat: ["none", "one", "all"][mk.repeatMode] || "none",
    };
  };
  const front = mk.storefrontId || mk.storefrontCountryCode || "de";
  const api = async (path, params) => {
    const answer = await mk.api.music(path.replace("{front}", front), params || {});
    return answer.data || {};
  };
  const row = (r) => {
    const at = r.attributes || {};
    return {
      id: r.id,
      kind: r.type.replace("library-", ""),
      library: r.type.startsWith("library-"),
      title: at.name || "",
      artist: at.artistName || at.curatorName || "",
      album: at.albumName || "",
      artwork: art(at.artwork),
    };
  };

  if (command === "state") return now();
  if (command === "search") {
    const types = "songs,artists,albums,playlists,stations";
    const found = await api("/v1/catalog/{front}/search", {
      term: args.term, types, limit: args.limit, with: "topResults", l: "de-DE",
    });
    const results = found.results || {};
    const rows = [];
    const add = (list, top) => {
      for (const r of (list && list.data) || []) {
        if (types.includes(r.type) && !rows.some((x) => x.id === r.id)) rows.push({ ...row(r), top });
      }
    };
    add(results.topResults || results.top, true);
    for (const type of types.split(",")) add(results[type], false);
    let own = [];
    if (mk.isAuthorized) {
      try {
        const mine = await api("/v1/me/library/search", {
          term: args.term, types: "library-playlists,library-albums,library-songs", limit: args.limit,
        });
        own = Object.values(mine.results || {}).flatMap((list) => list.data.map(row));
      } catch {
        own = []; // Die eigene Mediathek ist nur eine Zugabe
      }
    }
    return { results: rows, library: own };
  }
  if (command === "playlists") {
    const all = [];
    for (let more = mk.isAuthorized, offset = 0; more && offset < 2000; offset += 100) {
      const part = await api("/v1/me/library/playlists", { limit: 100, offset });
      all.push(...(part.data || []).map(row));
      more = Boolean(part.next);
    }
    return { results: all };
  }
  if (command === "play") {
    const { kind, id, shuffle } = args;
    let queue;
    if (kind === "personal") {
      const stations = await api("/v1/catalog/{front}/stations", { "filter[identity]": "personal" });
      const own = (stations.data || [])[0];
      if (own) queue = { station: own.id };
    }
    if (kind === "library" || (kind === "personal" && !queue)) {
      const songs = await api("/v1/me/library/songs", { limit: 100 });
      queue = { songs: (songs.data || []).map((s) => s.id) };
      if (!queue.songs.length) return { ...now(), error: "empty" };
    }
    if (kind === "artists") {
      const top = await api(`/v1/catalog/{front}/artists/${id}/view/top-songs`, { limit: 50 });
      queue = { songs: (top.data || []).map((s) => s.id) };
      if (!queue.songs.length) return { ...now(), error: "empty" };
    }
    if (!queue) queue = { [kind.replace(/s$/, "")]: id };
    await mk.setQueue({ ...queue, startPlaying: false });
    try {
      if (!queue.station) mk.shuffleMode = shuffle ? 1 : 0;
      mk.autoplayEnabled = true; // danach geht es mit Ähnlichem weiter
    } catch {
      // nicht jede Warteschlange (Stationen) lässt das zu
    }
    mk.volume = 1; // laut und leise macht die Anlage
    await mk.play();
    for (let i = 0; i < 60 && stateName() !== "playing"; i++) await wait(250);
    return now();
  }
  if (command === "control") {
    const actions = {
      play: () => mk.play(),
      pause: () => mk.pause(),
      stop: () => mk.stop(),
      next: () => mk.skipToNextItem(),
      previous: () => mk.skipToPreviousItem(),
      restart: () => mk.seekToTime(0),
      shuffle_on: () => (mk.shuffleMode = 1),
      shuffle_off: () => (mk.shuffleMode = 0),
      repeat_one: () => (mk.repeatMode = 1),
      repeat_all: () => (mk.repeatMode = 2),
      repeat_off: () => (mk.repeatMode = 0),
    };
    await actions[args.action]();
    await wait(300);
    return now();
  }
  if (command === "sign_in") {
    mk.authorize().catch(() => {}); // öffnet Apples Anmeldefenster
    return now();
  }
  if (command === "sign_out") {
    await mk.unauthorize();
    return now();
  }
  return { ready: true, error: "unknown" };
})
