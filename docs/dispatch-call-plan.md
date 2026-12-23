# Plan: 113 police dispatch call transcription

Status: planning, nothing implemented yet. Discussed 2026-12-21.

Goal: use this server to transcribe emergency calls to the Vietnamese police (113,
the local equivalent of 911). The audio is phone quality and often unclear, and the
transcript must say who is talking: **caller** or **dispatcher**.

Verdict: feasible as a tool that helps the dispatcher and is reviewed by a person, not
as a transcript to trust blindly. How hard speaker separation is depends on how calls
are recorded (see open question).

## Open question (answer first)

**Does the call recorder save stereo files, with caller and dispatcher on separate
channels?** This decides the approach for speaker separation.

## 1. Telling caller and dispatcher apart

### A. Stereo recordings (preferred)
- Split the channels, transcribe each one separately, merge the results by timestamp
  into "Caller: … / Dispatcher: …".
- Exact, handles people talking over each other, needs no extra model.
- Required change: `load_audio` in `src/main.py` mixes down to mono (`-ac 1`), which
  throws the channels away. Decode each channel separately instead (ffmpeg
  `-af pan=mono|c0=c0` / `c0=c1`, or `-ac 2` and de-interleave in numpy).

### B. Mono recordings (fallback)
- Use sherpa-onnx offline speaker diarization (pyannote segmentation-3.0 plus a
  3D-Speaker/NeMo embedding model). Runs on CPU, same library already in use. Set
  `num_clusters=2`.
- It gives speaker A/B, not roles. To assign roles:
  - Simple: the speaker who says the greeting ("113 xin nghe", "Công an xin nghe") is
    the dispatcher.
  - Better: record a voice sample per dispatcher (the set is fixed) and match speaker
    embeddings against them.
- Expect mix-ups on narrowband audio, overlapping speech and very short turns ("vâng",
  "dạ").

## 2. Improvements, by impact

| Change | Why | Effort |
|-|-|-|
| Test set: 50–100 real calls, anonymized, typed out by hand | The only way to know whether a change helps (measure WER). Phone and noise tweaks often make results worse. | Medium (manual) |
| Cut long calls into segments with VAD, transcribe each with timestamps | `transcribe_array` decodes the whole clip at once: slow and less accurate on multi-minute calls. Timestamps are needed to line up speakers. | Small |
| Location hotwords: ward, district, street names, landmarks per province | Addresses matter most and are misheard most. A nationwide list causes false matches. Uses the existing hotwords.txt. | Small |
| Spoken numbers to digits ("số mười hai ngõ ba" → "số 12 ngõ 3", phone numbers) | Dispatchers need house and phone numbers as digits. | Medium |
| Light ffmpeg cleanup: high-pass ~100 Hz, `dynaudnorm` | Helps quiet or distant callers. Avoid heavy denoising (its artifacts confuse the model). Keep only if WER improves. Could also try sherpa-onnx GTCRN speech enhancement. | Small |
| Lower `VAD_THRESHOLD` | The current gate may drop a faint or whispering caller as silence. Losing a caller costs more than processing noise. | Trivial |
| Fine-tune the Zipformer on a few dozen hours of transcribed phone calls (k2/icefall) | Biggest gain. The model was mostly trained on wideband audio; upsampling 8 kHz phone audio doesn't restore the lost frequencies. | Large (GPU and labeled data) |
| Highlight low-confidence words in the UI | Shows the dispatcher what to double-check, especially in addresses. | Medium |

## 3. Risks

- **Stressed speech**: shouting, crying, panic and strong regional accents push
  accuracy well below clean-audio results. Fine-tuning is the only real fix.
- **Live use**: the `/ws/stream` preview re-decodes a sliding window every second,
  which works as a rough live view. True real-time help needs a streaming model;
  check whether a good Vietnamese streaming Zipformer exists.
- **Privacy and legal**: 113 recordings are highly sensitive. Keep everything on
  premises (as now) and give the test-set recordings the same access rules.

## 4. Live / streaming: current state

The live mode was built for dictation (one person speaks, then stops), not for an
ongoing phone call.

**Server** (`/ws/stream` in `src/main.py`):
- The client sends raw PCM16LE mono 16 kHz. Every time at least
  `STREAM_UPDATE_SECONDS` (1 s) of new audio has arrived, the server re-runs VAD and
  the full offline model on the whole current window, from the start.
- Once the window reaches `STREAM_WINDOW_SECONDS` (10 s), its text is locked in and a
  new window starts. Locked text is never revised.
- Each reply is the full preview so far. The "final" text comes from a separate
  `POST /transcribe` of the whole recording after the client stops.
- It is the offline model run repeatedly, not a true streaming model.

**Test page** (`static/index.html`): browser mic averaged down to 16 kHz, stops
automatically after silence, then POSTs the recording.

### Gaps vs a real call

| Gap | Effect |
|-|-|
| ~~The 10 s lock-in cuts at a fixed time, not at a pause~~ **Fixed 2026-12-22, see 5.5** | A word on the cut gets garbled or lost and is never fixed. About 20–30 cuts in a 3–5 min call. |
| Each pass re-decodes the whole window | About 5 s of audio decoded per 1 s of new audio. Limits how many calls one server can handle at once. Not measured. |
| Final text needs the client to stop and POST | A call has no "stop". Final text arrives only after hang-up; the dispatcher needs it during the call. |
| One mono stream, no timestamps | No caller/dispatcher labels, nothing to align two channels against. |
| Test page uses a clean wideband mic, with browser echo cancellation, noise suppression and auto-gain on by default | Far cleaner than a phone line: too optimistic. |
| Test page stops after silence | Real callers pause, panic, or put the phone down. The session must stay open. |
| Minor: the test page says the window default is 8.0, the code uses 10.0 | Out-of-date docs. |

## 5. Simulating real call conditions (do before more training/work)

### 5.1 Phone-line degradation (ffmpeg, offline)
Applied to clean recordings to produce test files:
- Resample to 8 kHz and keep only 300–3400 Hz (phone bandwidth).
- Codec round-trip: G.711 μ-law (`pcm_mulaw`, always available). AMR-NB / GSM if the
  imageio-ffmpeg build includes them (check `ffmpeg -codecs`).
- Drop random 20 ms frames at 1–5 % (packet loss).
- Mix background noise (traffic, crowd, wind, TV; e.g. MUSAN or DEMAND) at SNR 20 /
  10 / 5 dB.
- Vary loudness: whisper, far from the phone, shouting with clipping.
- Resample back to 16 kHz.

Partly built (2026-12-22): the replay page's "Phone line" option applies the same
simulation as the mic page's phone mode (μ-law only, no AMR/GSM; random rather than
bursty packet loss; noise level in dBFS rather than SNR) to whole recordings.

### 5.2 Real-time call replay (web page)

**Built (2026-12-22)**: `static/replay.html` (logic in `static/js/replay.js`, metrics
in `static/js/metrics.js`). A Python command-line version came first and was replaced
by the page, so the measurements live in one place.
- Pick recordings (any format the browser decodes) and optional reference
  transcripts: `call.txt`, or `call.caller.txt` / `call.dispatcher.txt` for split
  channels, or typed into the page.
- Streams each recording to `/ws/stream` in 20 ms frames on a real-time schedule
  (2× / 4× for quick checks), then POSTs it to `/transcribe?words=true`.
- Options: split stereo into caller/dispatcher, parallel copies with a start gap
  (load test), the phone line simulation.
- Results: update gap, word delay (first shown) and stable delay p50/p95, words never
  shown, rewrites per minute, WER of preview and final (with a reference), preview vs
  final, final request time. Downloads: a JSON report with every update and word
  time, plus the degraded audio when the phone line was on.
- Word times come from the server: `POST /transcribe?words=true` (new, optional)
  returns each word's start/end, approximate (token emission time; a word ends where
  the next starts, max 1 s).
- The tab must stay in front during a run (browsers slow background timers); the
  report flags `timing_unreliable` if it didn't.
- Not built: accuracy on addresses and phone numbers specifically.
- First run in headless Chrome (38 s mono + 36 s stereo test calls built from the
  model's sample clips, 2× speed, 2 copies = 6 sessions at once, local CPU): word
  delay p50 ~0.5 s / p95 ~1 s, 0–2 words never shown per session, final request
  1.3–2.4 s. These test calls repeat the same phrases, so use real calls for numbers.

### 5.3 Test material, cheapest to most realistic
1. Public Vietnamese datasets (VIVOS, Common Voice vi) passed through 5.1. Cheap, but
   read speech and calm.
2. Role-played 113 scripts (address, incident, panic) acted by staff, passed through 5.1.
3. Best: call the real 113 test line from a few mobile phones in noisy places and take
   the files from the real recorder. That gives the real channel, codec and recording
   format, and answers the stereo question.

### 5.4 Microphone as a live phone simulation

**Built (2026-12-22)**: "Phone mode" checkbox on `static/index.html`. Everything
below is implemented in the browser (no server flag). Additions: a role selector
(only used in file names), a mic-level slider for quiet or shouting callers, a noise
file option, and per-session downloads (original mic as webm, the degraded 16 kHz WAV
that was sent, and a timeline JSON with every preview update and setting change).
Tested in Node (filter response, μ-law, packet loss) and in headless Chrome with a
fake mic (start, live setting change, stop, downloads). Code: `static/js/mic.js`,
`static/js/phone-line.js`, `static/js/phone-settings.js`.
Useful for trying latency and the live UI by feel and for collecting role-play
material. Not a source of accuracy numbers: it isn't repeatable, and acted speech in
a quiet room is calmer than a real caller.

Add a "phone mode" to the test page:
- Turn off browser processing: `getUserMedia({audio: {echoCancellation: false,
  noiseSuppression: false, autoGainControl: false}})`. Otherwise the browser cleans
  the audio in ways a phone line doesn't.
- Degrade in the browser before sending: downsample to 8 kHz, band-pass 300–3400 Hz,
  μ-law encode/decode, optional random 20 ms frame drops and a noise-level slider,
  then upsample to 16 kHz. Alternatively, a server-side `SIMULATE_PHONE` flag applies
  the same chain to incoming audio, so every client gets it.
- Keep the session open (no auto-stop on silence) to behave like a call.
- **Save every session** (raw mic audio, the degraded audio sent, and the preview
  timeline). Once typed out by hand, the recordings become repeatable test files for
  the replay client (5.2).
- Two speakers: two people on two machines or headsets, one tab as "caller" and one
  as "dispatcher", each on its own WebSocket. This simulates stereo recording (one
  channel per side).
- Don't play audio through a real phone held near the mic: that degrades the audio
  twice and still isn't the real channel. For the real channel, use 5.3 item 3.

### 5.5 Likely fixes the tests will confirm
- **Done (2026-12-22): lock in text at pauses.** `/ws/stream` runs a per-socket
  Silero VAD; at a pause of `STREAM_PAUSE_SECONDS` (0.5 s) the audio up to the pause
  is transcribed once more and locked in (at least 1 s of audio, so a lone "dạ" waits
  for more). With no pause, the text is locked in at the quietest 50 ms once the
  window reaches `STREAM_WINDOW_SECONDS` (now 15 s). The VAD restarts at each lock-in
  point, so its buffer doesn't grow over a call.
  Measured on the replay page (real time, test calls from the model's sample clips):
  last preview vs final text 4.2 % → 0.0 % (call with pauses) and 7.4 % → 5.4 % (call
  without real pauses); word delay unchanged (p50 ~0.45 s, p95 ~1 s). Rewrites per
  minute rose on the call with pauses (38 → 57), because the locked text comes from
  its own pass and can differ slightly from the last preview (e.g. "ti vi" / "tivi").
  A 10.6 min simulated call: 77 lock-ins, longest window 8.2 s, pass time stable
  (p50 0.23 s).
- **Fixed (2026-12-22): long recordings in `/transcribe`.** Decoding a whole 10 min
  recording asked ONNX Runtime for 29 GB and failed. Recordings longer than
  `TRANSCRIBE_CHUNK_SECONDS` (30 s) are now decoded in pieces, each cut at the
  quietest 300 ms between 10 and 30 s into it, and the text and word times joined.
  10 min now takes ~9 s on local CPU (HTTP, with word times). Splitting changed
  nothing on the 38 s test call and 3.4 % of words on the 49 s call without real
  pauses, against decoding each file whole. Energy is used instead of Silero to find
  the cut: Silero over 10 min took 27 s.

## Order of work

1. Simulation tools: degradation script (5.1), replay client (5.2), phone mode on the
   test page (5.4). Record a baseline with the current server.
2. `/transcribe_call` (below) and the streaming fixes (5.5), each measured against
   the baseline.
3. Hotwords, number normalization, then fine-tuning only if the numbers call for it.

## Proposed first implementation

New endpoint `POST /transcribe_call` that returns a timestamped, speaker-labelled
transcript, for example:

```json
{"segments": [
  {"start": 0.4, "end": 2.1, "speaker": "dispatcher", "text": "113 xin nghe"},
  {"start": 2.3, "end": 6.8, "speaker": "caller", "text": "..."}
]}
```

- Stereo: split channels → VAD segments per channel → transcribe → merge by start time.
- Mono: VAD segments → sherpa-onnx diarization (2 speakers) → role assignment
  (greeting rule first, dispatcher voice matching later).
- Keep `/transcribe` unchanged.
