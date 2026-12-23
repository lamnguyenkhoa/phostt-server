// Mic test page: record, live preview over /ws/stream, final result from /transcribe.
// Phone mode routes the mic through the phone line simulation first.

import {
  Downloads, STREAM_SAMPLE_RATE, downsampleToPcm16, fileStamp, floatToPcm16, streamUrl,
  transcribe, wavBlob,
} from "./common.js";
import { PhoneLine, buildFrontEnd, dbToGain } from "./phone-line.js";
import { mountPhoneSettings } from "./phone-settings.js";

const startBtn = document.getElementById("start");
const stopBtn = document.getElementById("stop");
const previewCheckbox = document.getElementById("preview");
const phoneCheckbox = document.getElementById("phone");
const phoneBox = document.getElementById("phone-box");
const roleSelect = document.getElementById("role");
const statusEl = document.getElementById("status");
const transcriptEl = document.getElementById("transcript");
const rawEl = document.getElementById("raw");
const downloads = new Downloads(document.getElementById("downloads"));

const VAD_SILENCE_RMS_THRESHOLD = 0.01;
const VAD_AUTO_STOP_SILENCE_SECONDS = 2.0;

const phone = mountPhoneSettings(document.getElementById("phone-settings"), {
  hint: "Browser echo cancellation, noise suppression and auto-gain are turned off. " +
    "Both the live preview and the final result use the degraded audio. " +
    "Raise the mic level to simulate shouting (clipping), lower it for a quiet or distant caller. " +
    "Recording does not stop on silence: press Stop to hang up. " +
    "For two-person tests, use headphones and one tab per role, so each mic hears only one side. " +
    "Packet loss, mic level and noise level can be changed during the call.",
});

let mediaRecorder, recordedChunks, stream, audioCtx, source, processor, previewSocket;
let speechDetected = false;
let silenceSeconds = 0;
// Phone mode: the degraded PCM sent (also the final upload) and the live gain nodes.
let sentChunks, samplesSent, phoneLine, gains;
// Session log, downloadable as JSON: every preview update with the time it arrived.
let timeline, sessionStart;

phoneCheckbox.onchange = () => { phoneBox.hidden = !phoneCheckbox.checked; };

phone.onInput((s) => {
  if (!gains) return;
  gains.micGain.gain.value = dbToGain(s.micLevelDb);
  if (gains.noiseGain) gains.noiseGain.gain.value = dbToGain(s.noiseLevelDb);
});
// Log changes made during a call, so the timeline says which settings each part had.
phone.onChange(() => {
  if (timeline?.phone_mode && mediaRecorder?.state === "recording") {
    timeline.setting_changes.push({ t: elapsed(), ...phone.describe() });
  }
});

function elapsed() {
  return Math.round(performance.now() - sessionStart) / 1000;
}

function rms(float32) {
  let sum = 0;
  for (let i = 0; i < float32.length; i++) sum += float32[i] * float32[i];
  return Math.sqrt(sum / float32.length);
}

function openPreviewSocket() {
  const ws = new WebSocket(streamUrl());
  ws.binaryType = "arraybuffer";
  ws.onmessage = (e) => {
    // Ignore anything arriving after Stop -- the final result owns the transcript then.
    if (ws !== previewSocket) return;
    const { text } = JSON.parse(e.data);
    transcriptEl.textContent = text;
    timeline.updates.push({ t: elapsed(), audio_sent_s: samplesSent / STREAM_SAMPLE_RATE, text });
  };
  return ws;
}

function closePreviewSocket() {
  if (previewSocket) previewSocket.close();
  previewSocket = null;
}

function fail(message) {
  statusEl.textContent = message;
  startBtn.disabled = false;
  stopBtn.disabled = true;
}

startBtn.onclick = async () => {
  startBtn.disabled = true;
  stopBtn.disabled = false;
  transcriptEl.textContent = "";
  rawEl.textContent = "";
  transcriptEl.classList.toggle("preview", previewCheckbox.checked);
  downloads.clear();
  speechDetected = false;
  silenceSeconds = 0;
  const phoneMode = phoneCheckbox.checked;

  if (phoneMode && phone.validate()) return fail(phone.validate());

  statusEl.textContent = "requesting mic...";
  try {
    // navigator.mediaDevices only exists in a secure context: https:// or localhost.
    if (!navigator.mediaDevices) throw new Error("microphone needs https:// (or localhost); this page is " + location.origin);
    // In phone mode, turn off the browser's own cleanup: a phone line doesn't do it.
    const audio = phoneMode
      ? { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false }
      : true;
    stream = await navigator.mediaDevices.getUserMedia({ audio });
  } catch (err) {
    return fail("mic error: " + err.message);
  }

  sessionStart = performance.now();
  samplesSent = 0;
  sentChunks = [];
  timeline = {
    started_at: new Date().toISOString(),
    phone_mode: phoneMode,
    role: phoneMode ? roleSelect.value : null,
    settings: phoneMode ? phone.describe() : null,
    setting_changes: [],
    updates: [],
    final: null,
  };

  recordedChunks = [];
  mediaRecorder = new MediaRecorder(stream);
  mediaRecorder.ondataavailable = (e) => {
    if (e.data.size > 0) recordedChunks.push(e.data);
  };
  mediaRecorder.onstop = async () => {
    statusEl.textContent = "transcribing...";
    const originalBlob = new Blob(recordedChunks, { type: mediaRecorder.mimeType });
    // In phone mode the final pass gets the same degraded audio the preview got.
    const phoneWav = phoneMode ? wavBlob(sentChunks, STREAM_SAMPLE_RATE) : null;
    try {
      const data = phoneWav
        ? await transcribe(phoneWav, "call.wav", { format: true })
        : await transcribe(originalBlob, "recording.webm", { format: true });
      transcriptEl.textContent = data.formatted || data.text || "(no speech detected)";
      // Keep the raw words visible: a wrong digit is easy to miss in the formatted text.
      rawEl.textContent = data.text ? `Raw text: ${data.text}` : "";
      transcriptEl.classList.remove("preview");
      timeline.final = { t: elapsed(), text: data.text, formatted: data.formatted };
      statusEl.textContent = "done";
    } catch (err) {
      statusEl.textContent = "error: " + err.message;
    }
    const base = `session-${phoneMode ? timeline.role : "mic"}-${fileStamp(new Date(timeline.started_at))}`;
    downloads.add(originalBlob, `${base}-original.webm`, "original mic");
    if (phoneWav) downloads.add(phoneWav, `${base}-phone.wav`, "phone audio (sent to server)");
    const json = new Blob([JSON.stringify(timeline, null, 2)], { type: "application/json" });
    downloads.add(json, `${base}-timeline.json`, "timeline");
  };
  mediaRecorder.start();

  if (previewCheckbox.checked) previewSocket = openPreviewSocket();

  // Local silence detection decides *when* to stop recording (not in phone mode: a call
  // stays open through pauses); the same audio is also streamed for the live preview.
  // The final transcript always comes from the whole recording, buffered client-side
  // and sent as a single file once stopped.
  audioCtx = new AudioContext();
  source = audioCtx.createMediaStreamSource(stream);
  processor = audioCtx.createScriptProcessor(4096, 1, 1);
  phoneLine = phoneMode ? new PhoneLine(audioCtx.sampleRate) : null;
  processor.onaudioprocess = (e) => {
    const input = e.inputBuffer.getChannelData(0);
    const pcm = phoneLine
      ? floatToPcm16(phoneLine.process(input, phone.settings()))
      : downsampleToPcm16(input, audioCtx.sampleRate);
    if (phoneLine) sentChunks.push(pcm);
    if (previewSocket && previewSocket.readyState === WebSocket.OPEN) {
      previewSocket.send(pcm.buffer);
      samplesSent += pcm.length;
    }
    if (phoneLine) {
      const t = Math.floor(elapsed());
      statusEl.textContent = `on call (${roleSelect.value}) ${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
      return;
    }
    if (rms(input) < VAD_SILENCE_RMS_THRESHOLD) {
      if (speechDetected) {
        silenceSeconds += input.length / audioCtx.sampleRate;
        if (silenceSeconds >= VAD_AUTO_STOP_SILENCE_SECONDS) {
          statusEl.textContent = "stopped (silence detected)";
          stopRecording();
        }
      }
    } else {
      speechDetected = true;
      silenceSeconds = 0;
    }
  };
  if (phoneMode) gains = buildFrontEnd(audioCtx, source, processor, phone.settings(), phone.noiseFileBuffer);
  else source.connect(processor);
  processor.connect(audioCtx.destination);

  if (!phoneMode) statusEl.textContent = "recording...";
};

function stopRecording() {
  if (!mediaRecorder || mediaRecorder.state === "inactive") return;
  startBtn.disabled = false;
  stopBtn.disabled = true;

  closePreviewSocket();
  gains = null;
  processor && processor.disconnect();
  source && source.disconnect();
  audioCtx && audioCtx.close();
  stream && stream.getTracks().forEach((t) => t.stop());

  mediaRecorder.stop();
}

stopBtn.onclick = () => {
  statusEl.textContent = "stopping...";
  stopRecording();
};
