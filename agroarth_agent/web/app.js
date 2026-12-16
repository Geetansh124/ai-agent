const byId = (id) => document.getElementById(id);
const log = byId("conversation");
const status = byId("status");
const composer = byId("composer");
const fileInput = byId("file");
const voiceButton = byId("voice");
const message = byId("message");
let attachment = null;
let sessionRequest;
let voiceSession = null;
let dragDepth = 0;

async function request(path, payload) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(75000),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "The request failed.");
  return result;
}

function getSession() {
  const storageKey = "agroarth-conversation";
  let previous = null;
  try {
    previous = sessionStorage.getItem(storageKey);
  } catch {
    // A restricted browser session can still start a fresh conversation.
  }
  sessionRequest ??= request("/api/session", { session: previous }).then((result) => {
    try {
      sessionStorage.setItem(storageKey, result.session);
    } catch {
      // Keep the current conversation in this page even when storage is unavailable.
    }
    return result;
  }).catch((error) => {
    sessionRequest = null;
    throw error;
  });
  return sessionRequest;
}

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
  if ((!text && !pdf) || byId("send").disabled) return;
  byId("send").disabled = true;
  try {
    status.textContent = "Working…";
    const { session } = await getSession();
    if (!pdf && voiceSession?.socket?.readyState === WebSocket.OPEN) {
      voiceSession.socket.send(JSON.stringify({ type: "text", text }));
      addTurn("You", text);
    } else {
      const payload = { session, text };
      if (pdf) payload.attachment = await readFile(pdf);
      const result = await request("/api/chat", payload);
      addTurn("You", [text, pdf?.name].filter(Boolean).join("\n"));
      addTurn("AgroArth", result.answer);
    }
    if (message.value.trim() === text) message.value = "";
    if (attachment === pdf) setAttachment(null);
    status.textContent = voiceSession ? "Voice is connected." : "";
  } catch (error) {
    status.textContent = error.name === "TimeoutError" ? "The request timed out. Try again." : error.message;
  } finally {
    byId("send").disabled = false;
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
  status.textContent = detail;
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
    playVoice(voice, event.data);
    return;
  }
  const { kind, text, finished } = JSON.parse(event.data);
  if (kind === "interrupted") clearAudio(voice);
  if (kind === "error") stopVoice(voice, text);
  if (kind === "working") status.textContent = text;
  if (kind === "sources") addTurn("Document answer", text);
  if (kind === "complete" || kind === "interrupted") {
    voice.transcripts = {};
    status.textContent = "Voice is connected.";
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
  if (voiceSession) {
    stopVoice(voiceSession);
    return;
  }
  const voice = { playing: new Set(), nextAudio: 0, transcripts: {} };
  voiceSession = voice;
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
    const [{ session }] = await Promise.all([getSession(), voice.audio.audioWorklet.addModule("/audio.js")]);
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
        if (voice.socket.readyState === WebSocket.OPEN && voice.socket.bufferedAmount < 32000) voice.socket.send(data);
      };
      voice.audio.createMediaStreamSource(voice.stream).connect(voice.node);
      voice.node.connect(voice.audio.destination);
      status.textContent = "Voice is connected. You can speak now.";
    };
  } catch (error) {
    const denied = error.name === "NotAllowedError" || error.name === "NotFoundError";
    stopVoice(voice, denied ? "Microphone unavailable. Check your permissions or continue in chat." : error.message);
  }
});

window.addEventListener("pagehide", () => { if (voiceSession) stopVoice(voiceSession); });
