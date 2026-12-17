const byId = (id) => document.getElementById(id);
const log = byId("conversation");
const status = byId("status");
const composer = byId("composer");
const fileInput = byId("file");
const voiceButton = byId("voice");
const message = byId("message");
const sessions = byId("sessions");
const languageSelect = byId("language");
const newSession = byId("new-session");
const sendButton = byId("send");
const memoryPanel = byId("memory");
const profile = byId("profile");
const memoryStatus = byId("memory-status");
const learnedMemory = byId("learned-memory");
const saveProfile = byId("save-profile");
const clearProfile = byId("clear-profile");
const storageKey = "agroarth-conversation";
let attachment = null;
let activeSession = null;
let activeLanguage = "en";
let voiceSession = null;
let dragDepth = 0;

async function request(path, payload) {
  const response = await fetch(path, {
    ...(payload === undefined ? {} : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
    signal: AbortSignal.timeout(75000),
  });
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error || "The request failed.");
    error.status = response.status;
    throw error;
  }
  return result;
}

function savedSession() {
  try {
    return sessionStorage.getItem(storageKey);
  } catch {
    return null;
  }
}

async function listConversations() {
  const { conversations } = await request("/api/sessions");
  const time = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
  sessions.replaceChildren(...conversations.map(({ session, created }, index) => new Option(
    `Conversation ${conversations.length - index} · ${time.format(created * 1000)}`, session,
  )));
  return conversations;
}

function setSessionControls(busy) {
  newSession.disabled = busy;
  sessions.disabled = busy || !sessions.options.length;
  languageSelect.disabled = busy || !activeSession || Boolean(voiceSession &&
    (voiceSession.switching || voiceSession.socket?.readyState !== WebSocket.OPEN));
}

function showLanguage(language) {
  activeLanguage = language;
  languageSelect.value = language;
  message.lang = language;
}

async function openConversation(session) {
  if (voiceSession) stopVoice(voiceSession, "");
  const { turns, language } = await request(`/api/sessions/${encodeURIComponent(session)}/history`);
  activeSession = session;
  showLanguage(language);
  sessions.value = session;
  try {
    sessionStorage.setItem(storageKey, session);
  } catch {
    // The cookie still keeps the conversation available in the list.
  }
  log.replaceChildren();
  for (const turn of turns) addTurn(turn.role, turn.text);
  message.value = "";
  setAttachment(null);
}

async function changeConversation(load) {
  setSessionControls(true);
  sendButton.disabled = voiceButton.disabled = true;
  status.textContent = "Loading conversation…";
  try {
    await openConversation(await load());
    status.textContent = "";
  } catch (error) {
    sessions.value = activeSession || "";
    status.textContent = error.message;
  } finally {
    setSessionControls(false);
    sendButton.disabled = voiceButton.disabled = !activeSession;
  }
}

async function createConversation() {
  const { session } = await request("/api/session", {});
  await listConversations();
  return session;
}

sessions.addEventListener("change", () => void changeConversation(() => sessions.value));
newSession.addEventListener("click", () => void changeConversation(createConversation));

function setMemoryControls(enabled) {
  profile.disabled = saveProfile.disabled = clearProfile.disabled = !enabled;
}

function showLearned(learned) {
  const labels = { crops: "Crops", units: "Units", reply_style: "Reply style" };
  const list = document.createElement("ul");
  for (const [category, value] of Object.entries(learned)) {
    const entry = document.createElement("li");
    entry.textContent = `${labels[category]}: ${value}`;
    list.append(entry);
  }
  learnedMemory.replaceChildren();
  if (list.children.length) {
    const heading = document.createElement("strong");
    heading.textContent = "Learned automatically";
    learnedMemory.append(heading, list);
  }
}

async function refreshLearned() {
  if (!memoryPanel.open || profile.disabled) return;
  try {
    showLearned((await request("/api/memory")).learned);
  } catch {
    // The panel can reload the current preferences the next time it opens.
  }
}

memoryPanel.addEventListener("toggle", async () => {
  if (!memoryPanel.open) return;
  if (!profile.disabled) {
    await refreshLearned();
    return;
  }
  memoryStatus.textContent = "Loading preferences…";
  try {
    const result = await request("/api/memory");
    profile.value = result.profile;
    showLearned(result.learned);
    memoryStatus.textContent = "";
    setMemoryControls(true);
  } catch (error) {
    memoryStatus.textContent = error.message;
  }
});

async function updateMemory(value) {
  if (profile.disabled) return;
  setMemoryControls(false);
  memoryStatus.textContent = "Saving preferences…";
  try {
    if (voiceSession) stopVoice(voiceSession);
    const result = await request("/api/memory", value === null ? { clear: true } : { profile: value });
    profile.value = result.profile;
    showLearned(result.learned);
    memoryStatus.textContent = value === null ? "Saved preferences cleared." : "Preferences updated.";
  } catch (error) {
    memoryStatus.textContent = error.message;
  } finally {
    setMemoryControls(true);
  }
}

byId("memory-form").addEventListener("submit", (event) => {
  event.preventDefault();
  void updateMemory(profile.value);
});
clearProfile.addEventListener("click", () => void updateMemory(null));

languageSelect.addEventListener("change", async () => {
  if (!activeSession) return;
  const language = languageSelect.value;
  if (voiceSession?.socket?.readyState === WebSocket.OPEN) {
    markLanguageSwitch(voiceSession);
    voiceSession.socket.send(JSON.stringify({ type: "language", language }));
    return;
  }
  setSessionControls(true);
  sendButton.disabled = voiceButton.disabled = true;
  try {
    const result = await request(`/api/sessions/${encodeURIComponent(activeSession)}/language`, { language });
    showLanguage(result.language);
    status.textContent = "";
  } catch (error) {
    showLanguage(activeLanguage);
    status.textContent = error.message;
  } finally {
    setSessionControls(false);
    sendButton.disabled = voiceButton.disabled = false;
  }
});

void changeConversation(async () => {
  const previous = savedSession();
  let conversations = await listConversations();
  if (previous && !conversations.some(({ session }) => session === previous)) {
    try {
      await request("/api/session", { session: previous });
      conversations = await listConversations();
    } catch (error) {
      if (error.status !== 404) throw error;
    }
  }
  return conversations.find(({ session }) => session === previous)?.session
    || conversations[0]?.session || await createConversation();
});

function addTurn(role, value) {
  const turn = document.createElement("article");
  turn.className = role === "You" ? "turn user" : "turn";
  const label = document.createElement("strong");
  label.textContent = role;
  const content = document.createTextNode(value);
  turn.append(label, content);
  log.append(turn);
  log.scrollTop = log.scrollHeight;
  return content;
}

function setAttachment(file) {
  attachment = file;
  byId("filename").textContent = file?.name || "";
  byId("attached").hidden = !file;
  fileInput.value = "";
}

function selectFile(files) {
  if (files.length !== 1 || !/\.pdf$/i.test(files[0].name)) {
    status.textContent = "Choose one PDF file.";
    return;
  }
  if (files[0].size > 8_000_000) {
    status.textContent = "The PDF exceeds the 8 MB limit.";
    return;
  }
  setAttachment(files[0]);
  status.textContent = "PDF ready to send with your message.";
}

byId("attach").addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => selectFile(fileInput.files));
byId("remove").addEventListener("click", () => {
  setAttachment(null);
  status.textContent = "PDF removed.";
  byId("attach").focus();
});
composer.addEventListener("dragenter", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  dragDepth++;
  composer.classList.add("dropping");
});
composer.addEventListener("dragover", (event) => {
  if (event.dataTransfer.types.includes("Files")) event.preventDefault();
});
composer.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) composer.classList.remove("dropping");
});
composer.addEventListener("drop", (event) => {
  if (!event.dataTransfer.files.length) return;
  event.preventDefault();
  dragDepth = 0;
  composer.classList.remove("dropping");
  selectFile(event.dataTransfer.files);
});

function readFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("The PDF could not be read."));
    reader.onload = () => resolve({ name: file.name, data: reader.result.split(",", 2)[1] });
    reader.readAsDataURL(file);
  });
}

composer.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = message.value.trim();
  const pdf = attachment;
  if ((!text && !pdf) || sendButton.disabled || !activeSession || voiceSession?.switching) return;
  const session = activeSession;
  sendButton.disabled = true;
  setSessionControls(true);
  try {
    status.textContent = "Working…";
    if (!pdf && voiceSession?.socket?.readyState === WebSocket.OPEN) {
      voiceSession.socket.send(JSON.stringify({ type: "text", text }));
      addTurn("You", text);
    } else {
      const payload = { session, text };
      if (pdf) payload.attachment = await readFile(pdf);
      const result = await request("/api/chat", payload);
      addTurn("You", [text, pdf?.name].filter(Boolean).join("\n"));
      addTurn("AgroArth", result.answer);
      void refreshLearned();
    }
    if (message.value.trim() === text) message.value = "";
    if (attachment === pdf) setAttachment(null);
    status.textContent = voiceSession ? "Voice is connected." : "";
  } catch (error) {
    status.textContent = error.name === "TimeoutError" ? "The request timed out. Try again." : error.message;
  } finally {
    sendButton.disabled = false;
    setSessionControls(false);
  }
});

function clearAudio(voice) {
  for (const source of voice.playing) {
    try { source.stop(); } catch { /* Playback may already have ended. */ }
  }
  voice.playing.clear();
  voice.nextAudio = 0;
}

function stopVoice(voice, detail = "Voice stopped.") {
  if (voiceSession !== voice) return;
  voiceSession = null;
  voice.stream?.getTracks().forEach((track) => track.stop());
  voice.node?.disconnect();
  if (voice.socket?.readyState === WebSocket.OPEN) {
    voice.socket.send(JSON.stringify({ type: "mic_end" }));
  }
  if (voice.socket && voice.socket.readyState < WebSocket.CLOSING) voice.socket.close();
  clearAudio(voice);
  if (voice.audio && voice.audio.state !== "closed") void voice.audio.close();
  voiceButton.textContent = "Start voice";
  voiceButton.setAttribute("aria-pressed", "false");
  showLanguage(activeLanguage);
  setSessionControls(sendButton.disabled);
  status.textContent = detail;
}

function markLanguageSwitch(voice) {
  voice.switching = true;
  clearAudio(voice);
  voice.transcripts = {};
  languageSelect.disabled = true;
  status.textContent = "Switching language…";
}

function playVoice(voice, data) {
  const pcm = new Int16Array(data);
  if (!pcm.length) return;
  const buffer = voice.audio.createBuffer(1, pcm.length, 24000);
  const channel = buffer.getChannelData(0);
  for (let i = 0; i < channel.length; i++) channel[i] = pcm[i] / 32768;
  const source = voice.audio.createBufferSource();
  source.buffer = buffer;
  source.connect(voice.audio.destination);
  const start = Math.max(voice.audio.currentTime + 0.04, voice.nextAudio);
  voice.nextAudio = start + buffer.duration;
  voice.playing.add(source);
  source.onended = () => voice.playing.delete(source);
  source.start(start);
}

function handleVoice(voice, event) {
  if (voiceSession !== voice) return;
  if (event.data instanceof ArrayBuffer) {
    if (!voice.switching) playVoice(voice, event.data);
    return;
  }
  const { kind, text, finished, language } = JSON.parse(event.data);
  if (kind === "switching_language") {
    markLanguageSwitch(voice);
    return;
  }
  if (kind === "language" || kind === "language_error") {
    voice.switching = false;
    showLanguage(kind === "language" ? language : activeLanguage);
    setSessionControls(sendButton.disabled);
    status.textContent = kind === "language" ? `Voice language: ${languageSelect.selectedOptions[0].textContent}. Keep speaking.` : text;
    return;
  }
  if (kind === "error") {
    stopVoice(voice, text);
    return;
  }
  if (voice.switching) return;
  if (kind === "interrupted") clearAudio(voice);
  if (kind === "working") status.textContent = text;
  if (kind === "sources") addTurn("Document answer", text);
  if (kind === "complete" || kind === "interrupted") {
    voice.transcripts = {};
    status.textContent = "Voice is connected.";
    if (kind === "complete") void refreshLearned();
  }
  if (kind === "user" || kind === "assistant") {
    const caption = voice.transcripts[kind] ??= addTurn(kind === "user" ? "You" : "AgroArth", "");
    if (finished && text.trimStart().startsWith(caption.data.trimStart())) {
      caption.data = text;
    } else {
      caption.data += text;
    }
    log.scrollTop = log.scrollHeight;
    if (finished) delete voice.transcripts[kind];
  }
}

voiceButton.addEventListener("click", async () => {
  if (!activeSession) return;
  if (voiceSession) {
    stopVoice(voiceSession);
    return;
  }
  const session = activeSession;
  const voice = { playing: new Set(), nextAudio: 0, transcripts: {} };
  voiceSession = voice;
  languageSelect.disabled = true;
  voiceButton.textContent = "Stop voice";
  voiceButton.setAttribute("aria-pressed", "true");
  status.textContent = "Connecting voice…";
  try {
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) {
      throw new Error("Voice needs microphone access on localhost or HTTPS. Chat is available below.");
    }
    voice.audio = new AudioContext({ sampleRate: 16000 });
    await voice.audio.resume();
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true } });
    if (voiceSession !== voice) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    voice.stream = stream;
    await voice.audio.audioWorklet.addModule("/audio.js");
    if (voiceSession !== voice) return;
    const url = new URL(`/api/voice/${encodeURIComponent(session)}`, location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    voice.socket = new WebSocket(url);
    voice.socket.binaryType = "arraybuffer";
    voice.socket.onmessage = (event) => handleVoice(voice, event);
    voice.socket.onclose = () => stopVoice(voice, "Voice disconnected. Select Start voice to reconnect.");
    voice.socket.onerror = () => stopVoice(voice, "Voice could not connect. Try again or continue in chat.");
    voice.socket.onopen = () => {
      if (voiceSession !== voice) return;
      voice.node = new AudioWorkletNode(voice.audio, "agroarth-microphone");
      voice.node.port.onmessage = ({ data }) => {
        if (!voice.switching && voice.socket.readyState === WebSocket.OPEN && voice.socket.bufferedAmount < 32000) {
          voice.socket.send(data);
        }
      };
      voice.audio.createMediaStreamSource(voice.stream).connect(voice.node);
      voice.node.connect(voice.audio.destination);
      setSessionControls(sendButton.disabled);
      status.textContent = "Voice is connected. You can speak now.";
    };
  } catch (error) {
    const denied = error.name === "NotAllowedError" || error.name === "NotFoundError";
    stopVoice(voice, denied ? "Microphone unavailable. Check your permissions or continue in chat." : error.message);
  }
});

window.addEventListener("pagehide", () => { if (voiceSession) stopVoice(voiceSession); });
