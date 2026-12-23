// Call replay page: stream recorded calls to /ws/stream at the pace they were spoken,
// like a live call, then POST each one to /transcribe?words=true and measure the preview.

import { Downloads, STREAM_SAMPLE_RATE, fileStamp, floatToPcm16, streamUrl, transcribe, wavBlob } from "./common.js";
import { measure, words } from "./metrics.js";
import { degradeOffline } from "./phone-line.js";
import { mountPhoneSettings } from "./phone-settings.js";

const FRAME_MS = 20; // audio per WebSocket message, like phone audio packets

const $ = (id) => document.getElementById(id);
const filesInput = $("files");
const fileList = $("file-list");
const splitCheckbox = $("split");
const labelsInput = $("labels");
const speedSelect = $("speed");
const concurrencyInput = $("concurrency");
const staggerInput = $("stagger");
const tailWaitInput = $("tail-wait");
const phoneCheckbox = $("phone");
const startBtn = $("start");
const stopBtn = $("stop");
const statusEl = $("status");
const sessionsEl = $("sessions");
const resultsEl = $("results");
const downloads = new Downloads($("downloads"));

const phone = mountPhoneSettings($("phone-settings"), {
  hint: "Applied to each recording before it is streamed. Use it on clean recordings " +
    "(for example public datasets or role-plays recorded on a good mic); " +
    "recordings that already came through a phone line don't need it.",
});

// One entry per audio file: { name, base, channels: [Float32Array at 16 kHz], refs: {key: text} }.
// refs keys: "mono" for the whole file, or a channel label when channels are split.
let calls = [];
let running = null; // { aborted, sockets: Set, hiddenDuringRun }

phoneCheckbox.onchange = () => { $("phone-settings").hidden = !phoneCheckbox.checked; };
splitCheckbox.onchange = renderFileList;
labelsInput.onchange = renderFileList;

function labels() {
  const [left = "caller", right = "dispatcher"] = labelsInput.value.split(",").map((s) => s.trim()).filter(Boolean);
  return [left, right];
}

function baseName(name) {
  return name.replace(/\.[^.]+$/, "");
}

// ---- Loading files ---------------------------------------------------------------------

filesInput.onchange = async () => {
  const picked = [...filesInput.files];
  const texts = picked.filter((f) => f.name.toLowerCase().endsWith(".txt"));
  const audio = picked.filter((f) => !f.name.toLowerCase().endsWith(".txt"));
  statusEl.textContent = `loading ${audio.length} file(s)...`;
  calls = [];
  for (const file of audio) {
    try {
      // Decoding at 16 kHz makes the browser resample properly to the server's rate.
      const buffer = await new OfflineAudioContext(1, 1, STREAM_SAMPLE_RATE).decodeAudioData(await file.arrayBuffer());
      const channels = [];
      for (let c = 0; c < Math.min(2, buffer.numberOfChannels); c++) channels.push(buffer.getChannelData(c));
      // A "stereo" file with the same audio on both sides is really mono.
      if (channels.length === 2 && channels[0].every((v, i) => v === channels[1][i])) channels.pop();
      calls.push({ name: file.name, base: baseName(file.name), file, channels, refs: {} });
    } catch (err) {
      statusEl.textContent = `could not decode ${file.name}: ${err.message}`;
    }
  }
  // Reference transcripts picked together with the audio: call.txt (whole call) or
  // call.<label>.txt (one channel), e.g. call.caller.txt.
  for (const t of texts) {
    const name = baseName(t.name);
    for (const call of calls) {
      if (name === call.base) call.refs.mono = await t.text();
      else if (name.startsWith(call.base + ".")) call.refs[name.slice(call.base.length + 1)] = await t.text();
    }
  }
  if (!statusEl.textContent.startsWith("could not")) {
    statusEl.textContent = calls.length ? `${calls.length} recording(s) loaded` : "no audio files picked";
  }
  renderFileList();
};

function sessionKeys(call) {
  return splitCheckbox.checked && call.channels.length === 2 ? labels() : ["mono"];
}

function renderFileList() {
  fileList.replaceChildren();
  for (const call of calls) {
    const card = document.createElement("div");
    card.className = "file-card";
    const seconds = call.channels[0].length / STREAM_SAMPLE_RATE;
    const head = document.createElement("div");
    head.className = "file-head";
    head.textContent = `${call.name} — ${seconds.toFixed(1)} s, ${call.channels.length === 2 ? "stereo" : "mono"}`;
    if (splitCheckbox.checked && call.channels.length === 1) head.textContent += " (mono: streamed as one session)";
    card.append(head);

    const player = document.createElement("audio");
    player.controls = true;
    player.preload = "none";
    player.src = call.playerUrl ||= URL.createObjectURL(call.file);
    card.append(player);

    for (const key of sessionKeys(call)) {
      const label = document.createElement("label");
      label.className = "ref";
      label.append(key === "mono" ? "Reference transcript (optional)" : `Reference: ${key} (optional)`);
      const area = document.createElement("textarea");
      area.rows = 2;
      area.placeholder = "What was actually said. Case and punctuation are ignored.";
      area.value = call.refs[key] || "";
      area.oninput = () => { call.refs[key] = area.value; };
      label.append(area);
      card.append(label);
    }
    fileList.append(card);
  }
  startBtn.disabled = !calls.length || !!running;
}

// ---- Running ---------------------------------------------------------------------------

function sleep(ms, run) {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    run && run.onAbort.push(() => { clearTimeout(timer); resolve(); });
  });
}

function buildSessions() {
  const [left, right] = labels();
  const sessions = [];
  for (const call of calls) {
    const split = splitCheckbox.checked && call.channels.length === 2;
    const parts = split
      ? [{ key: left, audio: call.channels[0] }, { key: right, audio: call.channels[1] }]
      : [{ key: "mono", audio: mixdown(call.channels) }];
    for (const { key, audio } of parts) {
      const refText = (call.refs[key] || "").trim();
      sessions.push({
        label: key === "mono" ? call.base : `${call.base}:${key}`,
        file: call.name,
        channel: key === "mono" ? null : key,
        audio,
        ref: refText ? words(refText) : null,
      });
    }
  }
  return sessions;
}

function mixdown(channels) {
  if (channels.length === 1) return channels[0];
  const out = new Float32Array(channels[0].length);
  for (let i = 0; i < out.length; i++) out[i] = (channels[0][i] + channels[1][i]) / 2;
  return out;
}

function makeCard(run) {
  const card = document.createElement("div");
  card.className = "session-card";
  card.innerHTML = `<div class="session-head"><strong></strong> <span class="state">waiting</span></div>
    <progress max="1" value="0"></progress><div class="session-text preview"></div>`;
  card.querySelector("strong").textContent = run.label;
  sessionsEl.append(card);
  return {
    state: (s) => { card.querySelector(".state").textContent = s; },
    progress: (v) => { card.querySelector("progress").value = v; },
    text: (t, final = false) => {
      const el = card.querySelector(".session-text");
      el.textContent = t;
      el.classList.toggle("preview", !final);
    },
  };
}

async function runSession(run, delayMs, opts, state) {
  const card = makeCard(run);
  try {
    await streamSession(run, card, delayMs, opts, state);
  } catch (err) {
    card.state(`failed: ${err.message}`);
    throw err;
  }
}

async function streamSession(run, card, delayMs, opts, state) {
  await sleep(delayMs, state);
  if (state.aborted) return;

  const pcm = floatToPcm16(run.audio);
  const frame = (STREAM_SAMPLE_RATE * FRAME_MS) / 1000;
  const ws = new WebSocket(streamUrl());
  ws.binaryType = "arraybuffer";
  state.sockets.add(ws);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = () => reject(new Error("could not open /ws/stream"));
  });

  card.state("streaming");
  const start = performance.now();
  const now = () => Math.round(performance.now() - start) / 1000;
  let sent = 0, open = true;
  ws.onmessage = (e) => {
    if (!open) return;
    const { text } = JSON.parse(e.data);
    run.updates.push({ t: now(), audio_sent_s: sent / STREAM_SAMPLE_RATE, text });
    card.text(text);
  };

  // Send on a schedule rather than one frame per tick: if the browser delays timers
  // (background tab), the late frames go out together and the pace stays right overall.
  await new Promise((resolve) => {
    const timer = setInterval(() => {
      const due = Math.min(pcm.length, Math.floor(((performance.now() - start) / 1000) * opts.speed * STREAM_SAMPLE_RATE));
      while (!state.aborted && (sent + frame <= due || (due === pcm.length && sent < pcm.length))) {
        const end = Math.min(sent + frame, pcm.length);
        ws.send(pcm.subarray(sent, end));
        sent = end;
      }
      card.progress(sent / pcm.length);
      if (state.aborted || sent >= pcm.length) {
        clearInterval(timer);
        resolve();
      }
    }, FRAME_MS);
  });
  run.audioEndT = now();
  // The server only reruns once 1 s of new audio has arrived, so the last fraction of a
  // second is never previewed; wait for a pass that's still running.
  card.state("waiting for last preview");
  await sleep(opts.tailWait * 1000, state);
  open = false;
  ws.close();
  state.sockets.delete(ws);
  if (state.aborted) return card.state("stopped");

  card.state("final transcription");
  const t0 = performance.now();
  const data = await transcribe(wavBlob(pcm, STREAM_SAMPLE_RATE), "call.wav", { words: true });
  run.finalRequestS = Math.round(performance.now() - t0) / 1000;
  run.finalText = data.text;
  run.wordTimes = data.words;
  card.text(data.text, true);
  card.state("done");
}

startBtn.onclick = async () => {
  const opts = {
    speed: Number(speedSelect.value),
    concurrency: Math.max(1, Math.min(50, Number(concurrencyInput.value) || 1)),
    staggerS: Math.max(0, Number(staggerInput.value) || 0),
    tailWait: Math.max(0, Number(tailWaitInput.value) || 0),
    splitChannels: splitCheckbox.checked,
    labels: labels(),
    phoneMode: phoneCheckbox.checked,
  };
  if (opts.phoneMode && phone.validate()) {
    statusEl.textContent = phone.validate();
    return;
  }

  const state = running = { aborted: false, sockets: new Set(), onAbort: [], hiddenDuringRun: document.hidden };
  startBtn.disabled = true;
  stopBtn.disabled = false;
  sessionsEl.replaceChildren();
  resultsEl.replaceChildren();
  downloads.clear();
  const startedAt = new Date();

  try {
    const sessions = buildSessions();
    if (opts.phoneMode) {
      statusEl.textContent = "simulating the phone line...";
      for (const s of sessions) s.audio = await degradeOffline(s.audio, phone.settings(), phone.noiseFileBuffer);
    }

    const runs = [];
    for (let copy = 0; copy < opts.concurrency; copy++) {
      for (const s of sessions) {
        runs.push({
          ...s,
          label: opts.concurrency > 1 ? `${s.label}#${copy + 1}` : s.label,
          audioSeconds: s.audio.length / STREAM_SAMPLE_RATE,
          updates: [],
          delayMs: copy * opts.staggerS * 1000,
        });
      }
    }
    const longest = Math.max(...runs.map((r) => r.audioSeconds)) / opts.speed;
    const total = Math.round(longest + opts.tailWait + opts.staggerS * (opts.concurrency - 1));
    statusEl.textContent = `streaming ${runs.length} session(s), about ${total} s. ` +
      "Keep this tab in front: browsers slow down background tabs.";

    const outcomes = await Promise.allSettled(runs.map((r) => runSession(r, r.delayMs, opts, state)));
    if (state.aborted) {
      statusEl.textContent = "stopped";
      return;
    }
    const failed = outcomes.filter((o) => o.status === "rejected");
    const done = runs.filter((r, i) => outcomes[i].status === "fulfilled");
    for (const r of done) r.metrics = measure(r, opts.speed);
    renderResults(done);
    saveReport(done, opts, startedAt, state);
    statusEl.textContent = failed.length
      ? `done, ${failed.length} session(s) failed: ${failed[0].reason.message}`
      : "done";
    if (state.hiddenDuringRun) {
      statusEl.textContent += ". The tab was in the background during the run, so delays may be off.";
    }
  } catch (err) {
    statusEl.textContent = "error: " + err.message;
  } finally {
    running = null;
    startBtn.disabled = !calls.length;
    stopBtn.disabled = true;
  }
};

stopBtn.onclick = () => {
  if (!running) return;
  running.aborted = true;
  running.onAbort.forEach((f) => f());
  running.sockets.forEach((ws) => ws.close());
  statusEl.textContent = "stopping...";
};

document.addEventListener("visibilitychange", () => {
  if (running && document.hidden) running.hiddenDuringRun = true;
});

// ---- Results ---------------------------------------------------------------------------

const COLUMNS = [
  ["Session", (r) => r.label],
  ["Audio s", (r) => r.audioSeconds.toFixed(1)],
  ["Updates", (r) => r.metrics.updates],
  ["Update gap p50 / p95 s", (r) => pair(r.metrics.update_gap_p50_s, r.metrics.update_gap_p95_s)],
  ["Word delay p50 / p95 s", (r) => pair(r.metrics.word_delay_p50_s, r.metrics.word_delay_p95_s)],
  ["Stable after p50 / p95 s", (r) => pair(r.metrics.stable_delay_p50_s, r.metrics.stable_delay_p95_s)],
  ["Never shown", (r) => r.metrics.words_total != null ? `${r.metrics.words_never_previewed} / ${r.metrics.words_total}` : "–"],
  ["Rewrites / min", (r) => r.metrics.rewrites_per_min ?? "–"],
  ["WER preview", (r) => pct(r.metrics.wer_preview)],
  ["WER final", (r) => pct(r.metrics.wer_final)],
  ["Preview vs final", (r) => pct(r.metrics.preview_vs_final)],
  ["Final request s", (r) => r.metrics.final_request_s ?? "–"],
];

function pair(a, b) {
  return a == null ? "–" : `${a} / ${b}`;
}

function pct(x) {
  return x == null ? "–" : `${(x * 100).toFixed(1)}%`;
}

function renderResults(runs) {
  const table = document.createElement("table");
  table.className = "results";
  const head = table.createTHead().insertRow();
  for (const [name] of COLUMNS) {
    const th = document.createElement("th");
    th.textContent = name;
    head.append(th);
  }
  const body = table.createTBody();
  for (const r of runs) {
    const row = body.insertRow();
    for (const [, get] of COLUMNS) row.insertCell().textContent = get(r);
  }

  const notes = document.createElement("ul");
  notes.className = "notes";
  for (const note of [
    "Word delay: from the end of a spoken word until it first shows in the live preview. " +
      "Stable after: until it stops changing. Word times come from the final transcription.",
    "Never shown: words of the final transcription that never appeared in the live preview.",
    "Rewrites: words already on screen that a later update changed.",
    "WER needs a reference transcript. Preview vs final is the WER of the last preview against the final text.",
  ]) {
    const li = document.createElement("li");
    li.textContent = note;
    notes.append(li);
  }

  const texts = document.createElement("div");
  for (const r of runs) {
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = `${r.label}: texts`;
    details.append(summary);
    for (const [name, text] of [
      ["Last preview", r.updates.length ? r.updates[r.updates.length - 1].text : ""],
      ["Final", r.finalText],
      ["Reference", r.ref ? r.ref.join(" ") : "(none)"],
    ]) {
      const p = document.createElement("p");
      const b = document.createElement("strong");
      b.textContent = `${name}: `;
      p.append(b, text || "");
      details.append(p);
    }
    texts.append(details);
  }
  resultsEl.replaceChildren(table, notes, texts);
}

function saveReport(runs, opts, startedAt, state) {
  const report = {
    started_at: startedAt.toISOString(),
    page_url: location.href,
    options: opts,
    phone_settings: opts.phoneMode ? phone.describe() : null,
    timing_unreliable: state.hiddenDuringRun,
    sessions: runs.map((r) => ({
      label: r.label,
      file: r.file,
      channel: r.channel,
      audio_s: Math.round(r.audioSeconds * 100) / 100,
      has_ref: !!r.ref,
      metrics: r.metrics,
      final_text: r.finalText,
      final_request_s: r.finalRequestS,
      updates: r.updates,
      word_times: r.wordTimes,
    })),
  };
  const stamp = fileStamp(startedAt);
  downloads.add(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }),
    `replay-${stamp}.json`, "report (JSON)");
  if (opts.phoneMode) {
    // The degraded audio that was streamed, once per session (copies share it).
    for (const r of runs.filter((r) => !r.label.includes("#") || r.label.endsWith("#1"))) {
      downloads.add(wavBlob(floatToPcm16(r.audio), STREAM_SAMPLE_RATE),
        `replay-${stamp}-${r.label.replace(/[#:]/g, "_")}-phone.wav`, `${r.label} phone audio`);
    }
  }
}
