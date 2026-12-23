// Helpers shared by the test pages.

// The format /ws/stream expects: 16-bit signed PCM, little-endian, mono, 16 kHz.
export const STREAM_SAMPLE_RATE = 16000;

export function streamUrl() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}/ws/stream`;
}

export function floatToPcm16(float32) {
  const out = new Int16Array(float32.length);
  for (let i = 0; i < float32.length; i++) {
    const s = Math.max(-1, Math.min(1, float32[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

// Average-downsample to 16 kHz and convert to PCM16. Crude, but the plain mic preview
// is only for show.
export function downsampleToPcm16(float32, inRate) {
  const ratio = inRate / STREAM_SAMPLE_RATE;
  const out = new Int16Array(Math.floor(float32.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(Math.floor((i + 1) * ratio), float32.length);
    let sum = 0;
    for (let j = start; j < end; j++) sum += float32[j];
    const s = Math.max(-1, Math.min(1, sum / Math.max(1, end - start)));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

// Mono 16-bit WAV from Int16Array chunks (or one Int16Array).
export function wavBlob(chunks, sampleRate) {
  if (!Array.isArray(chunks)) chunks = [chunks];
  const total = chunks.reduce((n, c) => n + c.length, 0);
  const view = new DataView(new ArrayBuffer(44 + total * 2));
  const writeString = (offset, s) => {
    for (let i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i));
  };
  writeString(0, "RIFF");
  view.setUint32(4, 36 + total * 2, true);
  writeString(8, "WAVE");
  writeString(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);              // PCM
  view.setUint16(22, 1, true);              // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate
  view.setUint16(32, 2, true);              // block align
  view.setUint16(34, 16, true);             // bits per sample
  writeString(36, "data");
  view.setUint32(40, total * 2, true);
  let offset = 44;
  for (const chunk of chunks) {
    for (let i = 0; i < chunk.length; i++, offset += 2) view.setInt16(offset, chunk[i], true);
  }
  return new Blob([view.buffer], { type: "audio/wav" });
}

// POST audio to /transcribe. words=true also returns per-word times; format=true also
// returns "formatted", the text with digits, punctuation and capitals.
export async function transcribe(blob, filename, { words = false, format = false } = {}) {
  const query = new URLSearchParams();
  if (words) query.set("words", "true");
  if (format) query.set("format", "true");
  const form = new FormData();
  form.append("file", blob, filename);
  const res = await fetch(`/transcribe?${query}`, { method: "POST", body: form });
  if (!res.ok) throw new Error(`/transcribe answered ${res.status}`);
  return res.json();
}

// A row of download links; clear() also frees the blobs.
export class Downloads {
  constructor(el) {
    this.el = el;
    this.urls = [];
  }
  clear() {
    this.urls.forEach((url) => URL.revokeObjectURL(url));
    this.urls = [];
    this.el.replaceChildren();
  }
  add(blob, filename, label) {
    if (!this.el.childNodes.length) this.el.append("Download: ");
    const url = URL.createObjectURL(blob);
    this.urls.push(url);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.textContent = label;
    this.el.append(a);
  }
}

export function fileStamp(date = new Date()) {
  return date.toISOString().replace(/[:.]/g, "-").slice(0, 19);
}
