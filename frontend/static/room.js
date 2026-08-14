let roomCodeValue, ws, roomState, librarySongs = [], isAdmin = false;
const audio = document.getElementById("audio");
const $ = id => document.getElementById(id);

let reconnectTimer = null;
let applyingRemote = false;
let pendingRemotePlay = false;
let userHasInteracted = false;
let seekDragging = false;
let lastCommittedSeek = -1;
let lastRemoteSongId = null;
let loadGeneration = 0;
let clockOffsetMs = 0;
let clockSyncTimer = null;
let scheduledStartTimer = null;
let driftCorrectionTimer = null;
let rateCorrectionTimer = null;
let lastReadySongId = null;

async function initRoom() {
  roomCodeValue = new URLSearchParams(location.search).get("code")?.toUpperCase();
  if (!roomCodeValue) {
    location.href = "/dashboard.html";
    return;
  }

  installUnlock();
  bindPlayerControls();

  try {
    const me = await api("/me");
    localStorage.setItem("lisync_guest_user_id", String(me.id));
    roomState = await api("/rooms/" + roomCodeValue);
    renderRoom(roomState);
    librarySongs = await api("/songs");
    renderLibrary();
    renderQueue();
    connectWS();
  } catch (e) {
    alert(e.message);
    location.href = "/dashboard.html";
    return;
  }

  $("leaveBtn").onclick = leaveRoom;
  $("copyCode").onclick = () => navigator.clipboard?.writeText(roomCodeValue);
}

function bindPlayerControls() {
  $("playBtn").onclick = () => {
    if (!isAdmin || !roomState?.current_song) return;
    userHasInteracted = true;
    const position = Number(audio.currentTime) || Number(roomState.room.position) || 0;
    sendAction(audio.paused ? "PLAY" : "PAUSE", { position });
  };

  $("nextBtn").onclick = () => {
    userHasInteracted = true;
    if (isAdmin) sendAction("NEXT", { autoplay: true });
  };

  $("prevBtn").onclick = () => {
    userHasInteracted = true;
    if (isAdmin) sendAction("PREVIOUS", { autoplay: true });
  };

  $("rewindBtn").onclick = () => {
    userHasInteracted = true;
    if (isAdmin) seekTo((Number(audio.currentTime) || 0) - 10);
  };

  $("forwardBtn").onclick = () => {
    userHasInteracted = true;
    if (!isAdmin) return;
    const duration = Number(audio.duration);
    const target = (Number(audio.currentTime) || 0) + 10;
    seekTo(Number.isFinite(duration) ? Math.min(duration, target) : target);
  };

  $("shuffleBtn").onclick = () => {
    if (!isAdmin) return;
    sendAction("SET_SHUFFLE", { shuffle: !Boolean(roomState?.room?.shuffle) });
  };

  $("repeatBtn").onclick = () => {
    if (!isAdmin) return;
    const mode = roomState?.room?.repeat_mode || "off";
    const next = mode === "off" ? "one" : mode === "one" ? "all" : "off";
    sendAction("SET_REPEAT", { repeat_mode: next });
  };

  $("speedBtn").onclick = () => {
    if (!isAdmin) return;
    const values = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];
    const current = Number(roomState?.room?.playback_rate || 1);
    const index = values.findIndex(v => Math.abs(v - current) < 0.01);
    const next = values[(index + 1 + values.length) % values.length];
    sendAction("SET_RATE", { playback_rate: next, position: Number(audio.currentTime) || 0 });
  };

  $("loopABtn").onclick = () => {
    if (!isAdmin || !roomState?.current_song) return;
    sendAction("SET_LOOP_A", { loop_start: Number(audio.currentTime) || 0 });
  };

  $("loopBBtn").onclick = () => {
    if (!isAdmin || !roomState?.current_song) return;
    sendAction("SET_LOOP_B", { loop_end: Number(audio.currentTime) || 0 });
  };

  $("loopClearBtn").onclick = () => {
    if (isAdmin) sendAction("CLEAR_LOOP");
  };

  $("volume").oninput = e => {
    audio.volume = clamp(Number(e.target.value), 0, 1);
    if (audio.volume > 0) audio.muted = false;
    updateMuteButton();
  };

  $("muteBtn").onclick = () => {
    audio.muted = !audio.muted;
    updateMuteButton();
  };

  const seek = $("seek");
  seek.onpointerdown = () => { seekDragging = true; };
  seek.onpointerup = () => {
    seekDragging = false;
    if (isAdmin) commitSeek();
  };
  seek.oninput = () => {
    const duration = Number(audio.duration);
    if (!Number.isFinite(duration) || duration <= 0) return;
    const position = (Number(seek.value) / 1000) * duration;
    $("currentTime").textContent = fmt(position);
  };
  seek.onchange = () => {
    seekDragging = false;
    if (isAdmin) commitSeek();
  };

  audio.addEventListener("timeupdate", updateTimeline);
  audio.preload = "auto";
  audio.addEventListener("loadedmetadata", () => {
    $("duration").textContent = fmt(audio.duration);
    updateTimeline();
  });
  audio.addEventListener("canplay", () => {
    const songId = Number(audio.dataset.songId || 0);
    if (songId && lastReadySongId !== songId) {
      lastReadySongId = songId;
      sendAction("AUDIO_READY", { song_id: songId });
    }
  });
  audio.addEventListener("ended", () => {
    if (!isAdmin || !roomState?.current_song) return;
    sendAction("SONG_ENDED");
  });
  audio.addEventListener("error", () => {
    if (roomState?.current_song && audio.error) showToast("Unable to play this audio file");
  });
}

function commitSeek() {
  const duration = Number(audio.duration);
  if (!Number.isFinite(duration) || duration <= 0) return;
  const position = clamp((Number($("seek").value) / 1000) * duration, 0, duration);
  if (Math.abs(position - lastCommittedSeek) < 0.05) return;
  lastCommittedSeek = position;
  audio.currentTime = position;
  sendAction("SEEK", { position });
}

function seekTo(position) {
  if (!Number.isFinite(position)) return;
  const duration = Number(audio.duration);
  const target = Number.isFinite(duration) ? clamp(position, 0, duration) : Math.max(0, position);
  lastCommittedSeek = target;
  try { audio.currentTime = target; } catch (_) {}
  sendAction("SEEK", { position: target });
}

function updateTimeline() {
  if (!seekDragging) {
    $("currentTime").textContent = fmt(audio.currentTime);
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      $("seek").value = String(Math.round((audio.currentTime / audio.duration) * 1000));
    }
  }

  const r = roomState?.room;
  const a = Number(r?.loop_start);
  const b = Number(r?.loop_end);
  if (Number.isFinite(a) && Number.isFinite(b) && b > a && audio.currentTime >= b - 0.08) {
    applyingRemote = true;
    try { audio.currentTime = a; } catch (_) {}
    applyingRemote = false;
  }
}

function installUnlock() {
  const fn = () => {
    userHasInteracted = true;
    if (pendingRemotePlay) tryStartPlayback();
  };
  ["pointerdown", "keydown", "touchstart"].forEach(ev => document.addEventListener(ev, fn, { passive: true }));
}

function serverNowMs() { return Date.now() + clockOffsetMs; }

function clearScheduledStart() {
  if (scheduledStartTimer) { clearTimeout(scheduledStartTimer); scheduledStartTimer = null; }
}

function schedulePlayback(playAtMs) {
  clearScheduledStart();
  const delay = Math.max(0, Number(playAtMs || serverNowMs()) - serverNowMs());
  if (delay > 20) {
    scheduledStartTimer = setTimeout(() => { scheduledStartTimer = null; tryStartPlayback(); }, delay);
  } else {
    tryStartPlayback();
  }
}

function tryStartPlayback() {
  if (!pendingRemotePlay || !roomState?.room?.is_playing || !audio.src) return;
  const r = roomState.room;
  const serverNow = serverNowMs();
  const serverSnapshot = Number(r.server_time || Date.now() / 1000) * 1000;
  const playAt = Number(r.play_at || serverSnapshot);
  if (serverNow < playAt) { schedulePlayback(playAt); return; }
  audio.play().then(() => {
    pendingRemotePlay = false;
    setSync("● Live", true);
  }).catch(() => {
    pendingRemotePlay = true;
    if (userHasInteracted) showToast("Press play to allow audio playback");
  });
}

function stateTarget(r) {
  const position = Math.max(0, Number(r.position || 0));
  if (!r.is_playing) return position;
  const snapshotMs = Number(r.server_time || Date.now() / 1000) * 1000;
  const playAtMs = Number(r.play_at || snapshotMs);
  const effectiveStart = Math.max(snapshotMs, playAtMs);
  return position + Math.max(0, (serverNowMs() - effectiveStart) / 1000) * Number(r.playback_rate || 1);
}

function requestClockSync() {
  if (ws?.readyState !== WebSocket.OPEN) return;
  ws.send(JSON.stringify({ action: "CLOCK_SYNC", client_time: Date.now() }));
}

function startClockSync() {
  clearInterval(clockSyncTimer);
  requestClockSync();
  clockSyncTimer = setInterval(requestClockSync, 5000);
}

function startDriftCorrection() {
  clearInterval(driftCorrectionTimer);
  clearTimeout(rateCorrectionTimer);
  driftCorrectionTimer = setInterval(() => {
    const r = roomState?.room;
    if (!r?.is_playing || !audio.src || audio.paused) return;
    const target = stateTarget(r);
    const drift = target - (Number(audio.currentTime) || 0);
    const abs = Math.abs(drift);
    if (abs > 0.28) {
      applyingRemote = true;
      try { audio.currentTime = Math.max(0, target); } catch (_) {}
      applyingRemote = false;
      audio.playbackRate = Number(r.playback_rate || 1);
      return;
    }
    if (abs > 0.07) {
      const base = Number(r.playback_rate || 1);
      audio.playbackRate = clamp(base + Math.sign(drift) * Math.min(0.06, abs * 0.12), 0.5, 2);
      clearTimeout(rateCorrectionTimer);
      rateCorrectionTimer = setTimeout(() => { audio.playbackRate = base; }, 900);
    }
  }, 500);
}

function setSync(text, online = true) {
  $("syncStatus").textContent = text;
  $("syncDot").classList.toggle("online", online);
}

async function connectWS() {
  clearTimeout(reconnectTimer);
  try {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/rooms/${roomCodeValue}?guest_id=${encodeURIComponent(guestId())}`);

    ws.onopen = () => {
      setSync("● Live", true);
      sendAction("SYNC_REQUEST");
    };
    ws.onclose = () => {
      setSync("○ Offline", false);
      reconnectTimer = setTimeout(connectWS, 1800);
    };
    ws.onerror = () => ws.close();
    ws.onmessage = e => {
      try { handleWS(JSON.parse(e.data)); } catch (_) {}
    };
  } catch (_) {
    setSync("○ Reconnecting…", false);
    reconnectTimer = setTimeout(connectWS, 1800);
  }
}

function handleWS(data) {
  if (data.type === "CLOCK_SYNC") {
    const sent = Number(data.client_time);
    const received = Date.now();
    const server = Number(data.server_time) * 1000;
    if (Number.isFinite(sent) && Number.isFinite(server)) {
      const estimate = server - ((sent + received) / 2);
      clockOffsetMs = clockOffsetMs * 0.7 + estimate * 0.3;
    }
    return;
  }
  if (data.type === "ERROR") { showToast(data.message); return; }
  if (data.type === "PREPARE_PLAY") {
    setSync("◌ Preparing…", true);
    const songId = Number(data.song_id || 0);
    if (songId && Number(audio.dataset.songId || 0) === songId && audio.readyState >= HTMLMediaElement.HAVE_FUTURE_DATA) {
      sendAction("AUDIO_READY", { song_id: songId });
    }
    return;
  }
  if (data.type === "ROOM_REFRESH") { refreshRoom(); return; }
  if (data.type === "STATE") {
    data.__receivedAt = performance.now();
    roomState = data;
    renderRoom(data);
    renderQueue();
    renderLibrary();
    applyState(data);
  }
}

async function refreshRoom() {
  try {
    const me = await api("/me");
    localStorage.setItem("lisync_guest_user_id", String(me.id));
    roomState = await api("/rooms/" + roomCodeValue);
    renderRoom(roomState);
    renderQueue();
    renderLibrary();
    roomState.__receivedAt = performance.now();
    applyState(roomState);
  } catch (_) {}
}

function renderRoom(data) {
  const r = data.room;
  isAdmin = r.admin_id === Number(localStorage.getItem("lisync_guest_user_id"));

  $("roomName").textContent = r.name;
  $("roomCode").textContent = r.code;
  $("roleBadge").textContent = isAdmin ? "👑 Admin" : "Member";
  $("playerMode").textContent = isAdmin ? "ADMIN" : "MEMBER";
  $("srPlayer").classList.toggle("member", !isAdmin);

  $("members").innerHTML = data.members.length
    ? data.members.map(m => `<div class="member"><span>👤 ${esc(m.display_name)}</span><span class="muted">${m.is_admin ? "Admin" : ""}</span></div>`).join("")
    : '<div class="empty">No members</div>';

  $("requestsWrap").style.display = isAdmin ? "block" : "none";
  $("requests").innerHTML = isAdmin
    ? (data.pending.length
      ? data.pending.map(m => `<div class="member"><span>${esc(m.display_name)}</span><span class="request-actions"><button class="accept" onclick="respond(${m.id},'accept')">Accept</button><button class="reject" onclick="respond(${m.id},'reject')">Reject</button></span></div>`).join("")
      : "<div class='empty'>No pending requests</div>")
    : "";

  const qr = data.queue_requests || [];
  $("songRequests").innerHTML = isAdmin
    ? (qr.length
      ? qr.map(q => `<div class="member"><div><strong>${esc(q.song.title)}</strong><div class="muted">Requested by ${esc(q.requester.display_name)}</div></div><span class="request-actions"><button class="accept" onclick="respondQueue(${q.id},'accept')">Add</button><button class="reject" onclick="respondQueue(${q.id},'reject')">Reject</button></span></div>`).join("")
      : "<div class='empty'>No song requests</div>")
    : "";

  const s = data.current_song;
  $("songTitle").textContent = s ? s.title : "Nothing selected";
  $("songArtist").textContent = s ? (s.artist || s.filename) : (isAdmin ? "Add a song to the queue" : "Waiting for admin");

  const controlIds = ["playBtn", "prevBtn", "nextBtn", "rewindBtn", "forwardBtn", "shuffleBtn", "repeatBtn", "speedBtn", "loopABtn", "loopBBtn", "loopClearBtn", "seek"];
  controlIds.forEach(id => {
    const el = $(id);
    if (el) el.disabled = !isAdmin || !s;
  });

  $("playBtn").textContent = r.is_playing ? "⏸" : "▶";
  $("playBtn").setAttribute("data-tip", r.is_playing ? "Pause" : "Play");
  $("shuffleBtn").classList.toggle("sr-active", Boolean(r.shuffle));
  $("shuffleBtn").setAttribute("aria-pressed", String(Boolean(r.shuffle)));

  const repeatLabel = r.repeat_mode === "one" ? "🔂" : r.repeat_mode === "all" ? "🔁" : "↻";
  $("repeatBtn").textContent = repeatLabel;
  $("repeatBtn").setAttribute("aria-pressed", String(r.repeat_mode !== "off"));
  $("repeatBtn").setAttribute("data-tip", r.repeat_mode === "one" ? "Repeat one" : r.repeat_mode === "all" ? "Repeat all" : "Repeat off");

  const rate = Number(r.playback_rate || 1);
  $("speedBtn").textContent = `${rate.toFixed(2).replace(/\.00$/, "")}×`;
  $("speedBtn").setAttribute("data-tip", `Playback speed: ${rate}×`);

  const a = Number(r.loop_start);
  const b = Number(r.loop_end);
  $("loopStatus").textContent = Number.isFinite(a) && Number.isFinite(b) && b > a
    ? `A ${fmt(a)}  →  B ${fmt(b)}`
    : Number.isFinite(a) ? `A ${fmt(a)}  →  set B` : "A/B loop off";
  $("loopABtn").classList.toggle("sr-active", Number.isFinite(a));
  $("loopBBtn").classList.toggle("sr-active", Number.isFinite(b));

  $("prevBtn").disabled = !isAdmin || !data.queue.length;
  $("nextBtn").disabled = !isAdmin || !data.queue.length;
  $("clearQueue").style.display = isAdmin ? "inline-flex" : "none";
  $("queueHint").textContent = isAdmin ? "You control playback and song approvals." : "Shared queue • playback is controlled by the admin.";
}

function renderQueue() {
  const list = $("queueList");
  const q = roomState?.queue || [];
  if (!q.length) {
    list.innerHTML = '<div class="empty">Queue is empty.</div>';
    return;
  }

  list.innerHTML = q.map((item, i) => {
    const active = String(roomState.room.current_song_id) === String(item.song.id);
    return `<div class="queue-item ${active ? "active" : ""}">
      <div class="queue-number">${i + 1}</div>
      <div class="queue-main" onclick="playQueueItem(${item.id})">
        <div class="song-title">${esc(item.song.title)}</div>
        <div class="muted">${esc(item.song.artist || item.song.filename)}</div>
      </div>
      ${active ? `<span class="playing-pill">${roomState.room.is_playing ? "▶ Playing" : "Ⅱ Paused"}</span>` : ""}
      ${isAdmin ? `<div class="queue-actions">
        <button class="btn tiny ghost" onclick="event.stopPropagation();moveQueue(${item.id},'up')" title="Move up">↑</button>
        <button class="btn tiny ghost" onclick="event.stopPropagation();moveQueue(${item.id},'down')" title="Move down">↓</button>
        <button class="btn tiny danger" onclick="event.stopPropagation();removeQueue(${item.id})" title="Remove">×</button>
      </div>` : ""}
    </div>`;
  }).join("");
}

function renderLibrary() {
  const l = $("library");
  if (!librarySongs.length) {
    l.innerHTML = '<div class="empty">No songs uploaded yet.</div>';
    return;
  }

  l.innerHTML = librarySongs.map(s => {
    const queued = (roomState?.queue || []).some(q => q.song.id === s.id);
    return `<div class="song admin-song">
      <div class="song-art">♪</div>
      <div class="song-info"><div class="song-title">${esc(s.title)}</div><div class="muted">${esc(s.artist || s.filename)}</div></div>
      ${isAdmin
        ? `<button class="btn tiny primary" onclick="addToQueue(${s.id})" ${queued ? "disabled" : ""}>${queued ? "In queue" : "Add to queue"}</button>`
        : `<button class="btn tiny primary" onclick="requestSong(${s.id})" ${queued ? "disabled" : ""}>${queued ? "In queue" : "Request"}</button>`}
    </div>`;
  }).join("");
}

function sendAction(action, extra = {}) {
  if (ws?.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ action, ...extra }));
  } else {
    showToast("Not connected to the room");
  }
}

function addToQueue(id) { if (isAdmin) sendAction("QUEUE_ADD", { song_id: id }); }
function removeQueue(id) { if (isAdmin && confirm("Remove this song from the queue?")) sendAction("QUEUE_REMOVE", { queue_id: id }); }
function moveQueue(id, direction) { if (isAdmin) sendAction("QUEUE_MOVE", { queue_id: id, direction }); }
function playQueueItem(id) { if (isAdmin) sendAction("QUEUE_PLAY", { queue_id: id }); }
function clearQueue() { if (isAdmin && confirm("Clear the entire queue?")) sendAction("QUEUE_CLEAR"); }

async function requestSong(songId) {
  try {
    const x = await api(`/rooms/${roomCodeValue}/queue-request`, { method: "POST", body: JSON.stringify({ song_id: songId }) });
    showToast(x.message);
    await refreshRoom();
  } catch (e) { showToast(e.message); }
}

async function respondQueue(id, action) {
  try {
    const x = await api(`/rooms/${roomCodeValue}/queue-request/${id}/${action}`, { method: "POST" });
    await refreshRoom();
    if (x.message) showToast(x.message);
  } catch (e) { showToast(e.message); }
}

function applyState(data) {
  const song = data.current_song;
  const r = data.room;
  const targetSongId = song ? String(song.id) : null;

  if (!song) {
    loadGeneration++;
    lastRemoteSongId = null;
    pendingRemotePlay = false;
    clearScheduledStart();
    applyingRemote = true;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    applyingRemote = false;
    $("playBtn").textContent = "▶";
    $("seek").value = "0";
    $("currentTime").textContent = "0:00";
    $("duration").textContent = "0:00";
    return;
  }

  const target = stateTarget(r);
  const changed = lastRemoteSongId !== targetSongId || audio.dataset.songId !== targetSongId;
  audio.playbackRate = Number(r.playback_rate || 1);
  pendingRemotePlay = Boolean(r.is_playing);

  if (changed) {
    const generation = ++loadGeneration;
    lastRemoteSongId = targetSongId;
    lastReadySongId = null;
    clearScheduledStart();
    applyingRemote = true;
    audio.pause();
    audio.dataset.songId = targetSongId;
    audio.src = song.url;
    audio.load();
    applyingRemote = false;

    const startAfterLoad = () => {
      if (generation !== loadGeneration) return;
      setAudioPosition(stateTarget(r));
      if (r.is_playing) {
        const playAt = Math.max(Number(r.play_at || 0) * 1000, Number(r.server_time || 0) * 1000);
        schedulePlayback(playAt);
      } else {
        pendingRemotePlay = false;
        clearScheduledStart();
        audio.pause();
      }
    };
    audio.addEventListener("canplay", startAfterLoad, { once: true });
  } else {
    if (r.is_playing) {
      const drift = Math.abs((Number(audio.currentTime) || 0) - target);
      if (drift > 0.28) setAudioPosition(target);
      const playAt = Math.max(Number(r.play_at || 0) * 1000, Number(r.server_time || 0) * 1000);
      schedulePlayback(playAt);
    } else {
      pendingRemotePlay = false;
      clearScheduledStart();
      applyingRemote = true;
      if (Math.abs((Number(audio.currentTime) || 0) - target) > 0.05) setAudioPosition(target);
      if (!audio.paused) audio.pause();
      applyingRemote = false;
    }
  }

  $("songTitle").textContent = song.title;
  $("songArtist").textContent = song.artist || song.filename || "";
  $("playBtn").textContent = r.is_playing ? "⏸" : "▶";
}

function setAudioPosition(position) {
  const duration = Number(audio.duration);
  const target = Number.isFinite(duration) ? clamp(position, 0, duration) : Math.max(0, position);
  try { audio.currentTime = target; } catch (_) {}
  lastCommittedSeek = target;
  updateTimeline();
}

function updateMuteButton() {
  $("muteBtn").textContent = audio.muted || audio.volume === 0 ? "🔇" : "🔊";
}

function clamp(value, min, max) { return Math.min(max, Math.max(min, Number(value) || 0)); }
function showToast(message) {
  let t = $("srToast");
  if (!t) {
    t = document.createElement("div");
    t.id = "srToast";
    t.className = "sr-toast";
    $("srPlayer").appendChild(t);
  }
  t.textContent = message;
  t.classList.add("show");
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.remove("show"), 2400);
}

function fmt(seconds) {
  seconds = Math.max(0, Math.floor(Number(seconds) || 0));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

async function respond(id, action) {
  try {
    await api(`/rooms/${roomCodeValue}/${action}`, { method: "POST", body: JSON.stringify({ user_id: id }) });
    refreshRoom();
  } catch (e) { showToast(e.message); }
}

async function leaveRoom() {
  if (!confirm("Leave this room?")) return;
  try {
    await api("/rooms/" + roomCodeValue + "/leave", { method: "POST" });
    location.href = "/dashboard.html";
  } catch (e) { showToast(e.message); }
}
