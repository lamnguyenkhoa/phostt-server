// Phone line simulation: makes audio sound like a phone call.
//
// Two stages:
// 1. buildFrontEnd(): a Web Audio graph for what happens at the caller's end: mic level,
//    background noise, clipping of the phone mic, 300 Hz high-pass.
// 2. PhoneLine: JavaScript for the line itself: 3.4 kHz low-pass, down to 8 kHz, G.711
//    mu-law, lost 20 ms packets, back up to 16 kHz (what the server expects).
// The mic page runs both live; degradeOffline() runs them on a whole recording.

import { STREAM_SAMPLE_RATE } from "./common.js";

const PHONE_SAMPLE_RATE = 8000;
const PACKET_SAMPLES = 160; // 20 ms at 8 kHz, the usual VoIP / mobile frame

export function dbToGain(db) {
  return Math.pow(10, db / 20);
}

// Windowed-sinc (Hamming) low-pass FIR taps, normalized to unity gain at DC.
function lowpassTaps(cutoffHz, sampleRate, numTaps) {
  const taps = new Float32Array(numTaps);
  const fc = cutoffHz / sampleRate;
  const m = numTaps - 1;
  let sum = 0;
  for (let i = 0; i < numTaps; i++) {
    const n = i - m / 2;
    const sinc = n === 0 ? 2 * fc : Math.sin(2 * Math.PI * fc * n) / (Math.PI * n);
    taps[i] = sinc * (0.54 - 0.46 * Math.cos((2 * Math.PI * i) / m));
    sum += taps[i];
  }
  for (let i = 0; i < numTaps; i++) taps[i] /= sum;
  return taps;
}

// FIR filter that keeps its history across chunks, so chunk edges don't click.
class Fir {
  constructor(taps, gain = 1) {
    this.taps = taps.map((t) => t * gain);
    this.history = new Float32Array(taps.length - 1);
  }
  process(x) {
    const m = this.history.length;
    const buf = new Float32Array(m + x.length);
    buf.set(this.history);
    buf.set(x, m);
    const y = new Float32Array(x.length);
    const taps = this.taps;
    for (let n = 0; n < x.length; n++) {
      let acc = 0;
      for (let k = 0; k < taps.length; k++) acc += taps[k] * buf[n + m - k];
      y[n] = acc;
    }
    this.history = buf.slice(buf.length - m);
    return y;
  }
}

// Linear-interpolation resampler that carries its position across chunks. Only used to
// go down to 8 kHz after the FIR has removed everything above the phone band.
class Resampler {
  constructor(inRate, outRate) {
    this.step = inRate / outRate;
    this.pos = 0;   // next output position; 0 = last sample of the previous chunk
    this.prev = 0;
  }
  process(x) {
    const out = [];
    let pos = this.pos;
    while (pos < x.length) {
      const i = Math.floor(pos);
      const a = i === 0 ? this.prev : x[i - 1];
      out.push(a + (x[i] - a) * (pos - i));
      pos += this.step;
    }
    this.pos = pos - x.length;
    if (x.length) this.prev = x[x.length - 1];
    return Float32Array.from(out);
  }
}

// G.711 mu-law, the codec of ordinary phone lines and most call recorders.
function linearToMulaw(sample) {
  const BIAS = 0x84, CLIP = 32635;
  const sign = sample < 0 ? 0x80 : 0;
  const s = Math.min(Math.abs(sample), CLIP) + BIAS;
  let exponent = 7;
  for (let mask = 0x4000; (s & mask) === 0 && exponent > 0; exponent--, mask >>= 1);
  const mantissa = (s >> (exponent + 3)) & 0x0f;
  return ~(sign | (exponent << 4) | mantissa) & 0xff;
}

function mulawToLinear(code) {
  code = ~code & 0xff;
  const exponent = (code >> 4) & 0x07;
  const s = ((((code & 0x0f) << 3) + 0x84) << exponent) - 0x84;
  return code & 0x80 ? -s : s;
}

// Drops random 20 ms packets. Like a phone's concealment, a lost packet repeats the last
// good one at half volume, and further losses in a row fade it out.
class LossyLink {
  constructor() {
    this.pending = new Float32Array(0);
    this.lastGood = new Float32Array(PACKET_SAMPLES);
    this.lostInARow = 0;
  }
  process(x, lossRate) {
    const buf = new Float32Array(this.pending.length + x.length);
    buf.set(this.pending);
    buf.set(x, this.pending.length);
    const usable = buf.length - (buf.length % PACKET_SAMPLES);
    const out = buf.slice(0, usable);
    for (let start = 0; start < usable; start += PACKET_SAMPLES) {
      const packet = out.subarray(start, start + PACKET_SAMPLES);
      if (Math.random() < lossRate) {
        this.lostInARow++;
        const fade = Math.pow(0.5, this.lostInARow);
        for (let i = 0; i < PACKET_SAMPLES; i++) packet[i] = this.lastGood[i] * fade;
      } else {
        this.lostInARow = 0;
        this.lastGood.set(packet);
      }
    }
    this.pending = buf.slice(usable);
    return out;
  }
}

// Stage 2: everything after the front end, ending at 16 kHz.
export class PhoneLine {
  constructor(inputRate) {
    this.bandLimit = new Fir(lowpassTaps(3400, inputRate, 161));
    this.down = new Resampler(inputRate, PHONE_SAMPLE_RATE);
    this.link = new LossyLink();
    // 2x upsampling: zero-stuff, then low-pass at 16 kHz (gain 2 restores the level).
    this.upFilter = new Fir(lowpassTaps(3800, STREAM_SAMPLE_RATE, 63), 2);
  }
  // settings: { codec: "mulaw" | "none", lossPercent }
  process(input, settings) {
    let x = this.down.process(this.bandLimit.process(input));
    if (settings.codec === "mulaw") {
      for (let i = 0; i < x.length; i++) {
        const s = Math.round(Math.max(-1, Math.min(1, x[i])) * 32767);
        x[i] = mulawToLinear(linearToMulaw(s)) / 32768;
      }
    }
    x = this.link.process(x, settings.lossPercent / 100);
    const stuffed = new Float32Array(x.length * 2);
    for (let i = 0; i < x.length; i++) stuffed[2 * i] = x[i];
    return this.upFilter.process(stuffed);
  }
}

// A looping noise buffer normalized to RMS 1, so the level reads as dBFS RMS.
function makeNoiseBuffer(ctx, type, fileBuffer) {
  let buffer;
  if (type === "file") {
    // Copy: normalizing in place would change the loaded file for the next run.
    buffer = ctx.createBuffer(fileBuffer.numberOfChannels, fileBuffer.length, fileBuffer.sampleRate);
    for (let c = 0; c < fileBuffer.numberOfChannels; c++) buffer.copyToChannel(fileBuffer.getChannelData(c), c);
  } else {
    const length = ctx.sampleRate * 10;
    buffer = ctx.createBuffer(1, length, ctx.sampleRate);
    const d = buffer.getChannelData(0);
    let brown = 0;
    for (let i = 0; i < length; i++) {
      const white = Math.random() * 2 - 1;
      if (type === "hiss") {
        d[i] = white;
      } else {
        brown = (brown + 0.02 * white) / 1.02;
        d[i] = brown;
      }
    }
    // Remove the drift so the loop point doesn't click.
    const drift = d[length - 1] - d[0];
    for (let i = 0; i < length; i++) d[i] -= (drift * i) / (length - 1);
  }
  const ch0 = buffer.getChannelData(0);
  let sum = 0;
  for (let i = 0; i < ch0.length; i++) sum += ch0[i] * ch0[i];
  const scale = 1 / Math.max(1e-9, Math.sqrt(sum / ch0.length));
  for (let c = 0; c < buffer.numberOfChannels; c++) {
    const data = buffer.getChannelData(c);
    for (let i = 0; i < data.length; i++) data[i] *= scale;
  }
  return buffer;
}

// Stage 1: source -> mic gain (+ noise) -> clip -> 300 Hz high-pass -> destination.
// settings: { micLevelDb, noise: "none" | "hiss" | "rumble" | "file", noiseLevelDb }.
// Returns the gain nodes, so live changes can be applied.
export function buildFrontEnd(ctx, source, destination, settings, noiseFileBuffer) {
  const micGain = ctx.createGain();
  micGain.gain.value = dbToGain(settings.micLevelDb);
  source.connect(micGain);

  // A phone mic clips: anything past full scale is flattened.
  const clipper = ctx.createWaveShaper();
  clipper.curve = new Float32Array([-1, 0, 1]);
  micGain.connect(clipper);

  let noiseGain = null;
  if (settings.noise !== "none") {
    const noise = ctx.createBufferSource();
    noise.buffer = makeNoiseBuffer(ctx, settings.noise, noiseFileBuffer);
    noise.loop = true;
    noiseGain = ctx.createGain();
    noiseGain.gain.value = dbToGain(settings.noiseLevelDb);
    noise.connect(noiseGain);
    noiseGain.connect(clipper);
    noise.start();
  }

  let node = clipper;
  for (let i = 0; i < 2; i++) {
    const highpass = ctx.createBiquadFilter();
    highpass.type = "highpass";
    highpass.frequency.value = 300;
    node.connect(highpass);
    node = highpass;
  }
  node.connect(destination);
  return { micGain, noiseGain };
}

// Both stages on a whole 16 kHz recording. Returns degraded 16 kHz audio.
export async function degradeOffline(samples, settings, noiseFileBuffer) {
  const ctx = new OfflineAudioContext(1, samples.length, STREAM_SAMPLE_RATE);
  const input = ctx.createBuffer(1, samples.length, STREAM_SAMPLE_RATE);
  input.copyToChannel(samples, 0);
  const source = ctx.createBufferSource();
  source.buffer = input;
  buildFrontEnd(ctx, source, ctx.destination, settings, noiseFileBuffer);
  source.start();
  const rendered = (await ctx.startRendering()).getChannelData(0);

  const line = new PhoneLine(STREAM_SAMPLE_RATE);
  const parts = [];
  for (let i = 0; i < rendered.length; i += 4096) parts.push(line.process(rendered.subarray(i, i + 4096), settings));
  const out = new Float32Array(parts.reduce((n, p) => n + p.length, 0));
  let offset = 0;
  for (const p of parts) {
    out.set(p, offset);
    offset += p.length;
  }
  return out;
}
