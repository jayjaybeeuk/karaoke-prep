const STATUS = Object.freeze({
  ready: "ready",
  processing: "processing",
  queued: "queued",
  failed: "failed",
});

const POLL_MS = 3000;
const MESSAGE_MS = 6000;
const QUEUE_KEY = "karaoke-prep.queue";

const $ = (id) => document.getElementById(id);
const video = $("video");

let songs = [];
let loaded = false;
let modelReady = true;
let lastResponse = "";
let queue = loadQueue();
let messageTimer;
let playing = null; // The song on screen, kept even if it later leaves the library

// --- Songs ---

async function refresh() {
  let text;
  try {
    const response = await fetch("api/songs");
    if (!response.ok) throw new Error();
    text = await response.text();
  } catch {
    showMessage("Can't reach Karaoke Prep. Check that it is still running.", {
      problem: true,
      connection: true,
    });
    return;
  }
  if ($("message").dataset.connection) hideMessage();
  // Redrawing only when something changed leaves focus and text selection alone
  if (text === lastResponse) return;
  lastResponse = text;
  ({ songs, modelReady } = JSON.parse(text));
  loaded = true;
  render();
}

async function poll() {
  if (!document.hidden) await refresh();
  setTimeout(poll, POLL_MS);
}

function isReady(name) {
  return songs.some((song) => song.name === name && song.status === STATUS.ready);
}

function searchable(text) {
  // So that "beyonce" finds "Beyoncé"
  return text.normalize("NFD").replace(/\p{Mn}/gu, "").toLowerCase();
}

function matches(song, words) {
  const text = searchable(`${song.title} ${song.artist ?? ""}`);
  return words.every((word) => text.includes(word));
}

// --- Drawing ---

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  // Titles come from MP3 tags, so they must only ever be added as text
  if (text) node.textContent = text;
  return node;
}

function button(label, description, id, onClick, className) {
  const node = element("button", className, label);
  node.type = "button";
  node.id = id;
  node.setAttribute("aria-label", description);
  node.addEventListener("click", onClick);
  return node;
}

function row(song, note, buttons) {
  const item = element("li", song.status);
  const details = element("div", "song");
  details.append(
    element("p", "title", song.title),
    element("p", "artist", song.artist ?? "Unknown artist"),
  );
  if (note) details.append(element("p", "note", note));
  item.append(details, ...buttons);
  return item;
}

function readyRow(song) {
  const item = row(song, song.hasLyrics === false ? "No lyrics on screen" : "", [
    button("Queue", `Queue ${song.title}`, `queue:${song.name}`, () => addToQueue(song)),
    button("Sing", `Sing ${song.title}`, `sing:${song.name}`, () => play(song), "primary"),
  ]);
  item.classList.toggle("playing", song.name === playing?.name);
  return item;
}

function pendingRow(song) {
  if (song.status === STATUS.failed) {
    return row(song, song.error, [
      button("Try again", `Try ${song.title} again`, `retry:${song.name}`, () => retry(song)),
    ]);
  }
  if (song.status !== STATUS.processing) return row(song, "Waiting its turn", []);
  const note = modelReady
    ? "Making the karaoke video. This can take a few minutes."
    : "Downloading the vocal removal model. This only happens once and needs the internet.";
  return row(song, note, []);
}

function queueRow(song, index) {
  return row(song, "", [
    button("Remove", `Remove ${song.title}`, `remove:${index}`, () => {
      queue.splice(index, 1);
      saveQueue();
      render();
    }),
  ]);
}

function render() {
  const focused = document.activeElement?.id;

  const words = searchable($("search").value).split(/\s+/).filter(Boolean);
  const found = songs.filter((song) => matches(song, words));
  const ready = found.filter((song) => song.status === STATUS.ready);
  const order = [STATUS.processing, STATUS.queued, STATUS.failed];
  const pending = found
    .filter((song) => song.status !== STATUS.ready)
    .sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status));

  $("songs").replaceChildren(...ready.map(readyRow));
  $("pending-songs").replaceChildren(...pending.map(pendingRow));
  $("pending").hidden = !pending.length;

  let empty = "";
  if (loaded && !ready.length) {
    if (words.length) empty = "No songs match your search.";
    else if (pending.length) empty = "Songs appear here once they are ready to sing.";
    else empty = "No songs yet. Add an MP3 to make your first karaoke video.";
  }
  $("songs-empty").textContent = empty;
  $("songs-empty").hidden = !empty;

  if (loaded) queue = queue.filter(isReady);
  const upNext = queue.map((name) => songs.find((song) => song.name === name)).filter(Boolean);
  $("queue").replaceChildren(...upNext.map(queueRow));
  $("queue-empty").hidden = upNext.length > 0;
  $("skip").hidden = !upNext.length;
  $("skip").textContent = playing ? "Skip to next" : "Start singing";

  video.hidden = !playing;
  $("screen-empty").hidden = Boolean(playing);
  $("now").hidden = !playing;
  $("now-title").textContent = playing?.title ?? "";
  $("now-artist").textContent = playing?.artist ?? "Unknown artist";
  $("stage").classList.toggle("idle", !playing && !upNext.length);
  document.title = playing ? `${playing.title} | Karaoke Prep` : "Karaoke Prep";

  if (focused) $(focused)?.focus({ preventScroll: true });
}

// --- Playing ---

function loadQueue() {
  try {
    const saved = JSON.parse(localStorage.getItem(QUEUE_KEY));
    return Array.isArray(saved) ? saved : [];
  } catch {
    return [];
  }
}

function saveQueue() {
  try {
    localStorage.setItem(QUEUE_KEY, JSON.stringify(queue));
  } catch {
    // Private browsing can block storage. The queue still works until the page closes.
  }
}

function addToQueue(song) {
  queue.push(song.name);
  saveQueue();
  render();
  showMessage(`${song.title} is number ${queue.length} in the queue.`);
}

function play(song) {
  playing = song;
  hideMessage();
  render();
  // Reusing one <video> keeps it full screen from one song to the next
  video.src = `api/songs/${encodeURIComponent(song.name)}/video`;
  video.play().catch(() => {
    // The browser wants a click first, or the "error" event below explains the problem
  });
  // Only scrolls if the screen is out of view, as it can be on a phone
  $("screen").scrollIntoView({ block: "nearest" });
}

function playNext() {
  const name = queue.shift();
  saveQueue();
  const song = songs.find((candidate) => candidate.name === name);
  if (song) play(song);
  else render();
}

$("skip").addEventListener("click", playNext);
video.addEventListener("ended", () => {
  if (queue.length) playNext();
});
video.addEventListener("error", () => {
  showMessage(`${playing.title} couldn't be played.`, { problem: true });
});
video.addEventListener("timeupdate", () => {
  const progress = video.duration ? (video.currentTime / video.duration) * 100 : 0;
  $("now-title").style.setProperty("--sung-so-far", `${progress}%`);
});

// --- Adding songs ---

async function send(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("The connection to Karaoke Prep was lost.");
  }
  if (response.ok) return;
  const body = await response.json().catch(() => ({}));
  throw new Error(body.error ?? "Something went wrong.");
}

async function addFiles(files) {
  const isLyrics = (file) => file.name.toLowerCase().endsWith(".lrc");
  // Lyrics go first, because they are only used if they are there before the song is processed
  const ordered = [...files].sort((a, b) => isLyrics(b) - isLyrics(a));
  const added = [];
  const problems = [];

  $("add").disabled = true;
  for (const [index, file] of ordered.entries()) {
    showMessage(`Adding ${index + 1} of ${ordered.length}: ${file.name}`);
    try {
      await send(`api/uploads/${encodeURIComponent(file.name)}`, { method: "PUT", body: file });
      added.push(file);
    } catch (error) {
      problems.push(`${file.name}: ${error.message}`);
    }
  }
  $("add").disabled = false;

  const songCount = added.filter((file) => !isLyrics(file)).length;
  if (problems.length) {
    showMessage(problems.join("\n"), { problem: true });
  } else if (songCount) {
    showMessage(songCount === 1 ? "Song added." : `${songCount} songs added.`);
  } else {
    showMessage("Lyrics added. They are used when you add an MP3 with the same name.");
  }
  await refresh();
}

async function retry(song) {
  try {
    await send(`api/songs/${encodeURIComponent(song.name)}/retry`, { method: "POST" });
  } catch (error) {
    showMessage(error.message, { problem: true });
  }
  await refresh();
}

$("add").addEventListener("click", () => $("files").click());
$("files").addEventListener("change", async (event) => {
  const files = [...event.target.files];
  event.target.value = ""; // So that choosing the same file again still counts as a change
  if (files.length) await addFiles(files);
});

const isFileDrag = (event) => event.dataTransfer?.types.includes("Files");
document.addEventListener("dragover", (event) => {
  if (!isFileDrag(event)) return;
  event.preventDefault();
  $("drop").hidden = false;
});
document.addEventListener("dragleave", (event) => {
  // No relatedTarget means the pointer left the window, not just one element
  if (!event.relatedTarget) $("drop").hidden = true;
});
document.addEventListener("drop", (event) => {
  if (!isFileDrag(event)) return;
  event.preventDefault();
  $("drop").hidden = true;
  if (event.dataTransfer.files.length) addFiles(event.dataTransfer.files);
});

// --- Messages ---

function showMessage(text, { problem = false, connection = false } = {}) {
  const message = $("message");
  message.textContent = text;
  message.hidden = false;
  message.classList.toggle("problem", problem);
  if (connection) message.dataset.connection = "lost";
  else delete message.dataset.connection;
  clearTimeout(messageTimer);
  if (!problem) messageTimer = setTimeout(hideMessage, MESSAGE_MS);
}

function hideMessage() {
  $("message").hidden = true;
}

$("search").addEventListener("input", render);
render();
poll();
