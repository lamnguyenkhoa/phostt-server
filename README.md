# phostt STT Server

Vietnamese speech-to-text server running the model behind
[phostt](https://github.com/ekhodzitsky/phostt): Zipformer-vi RNN-T, int8, ~75MB,
trained on ~70k hours of Vietnamese. It runs the same ONNX bundle through
[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx), so it installs with `uv sync` on
Windows and Linux: no Rust toolchain, no Docker, no GPU.

## Run

Prerequisite: [uv](https://docs.astral.sh/uv/). ffmpeg comes from the `imageio-ffmpeg`
wheel, so nothing else needs to be installed.

```bash
uv sync
uv run src/download_model.py     # optional: the server downloads the model on first start
uv run src/main.py               # http://0.0.0.0:8123
uv run src/main.py --port 9000
```

Then open `http://localhost:8123/static/index.html` (test pages, see below) or `/docs`.

`run-phostt-server.bat` / `run-phostt-server.sh` do the same and load `.env`. For
installing on another machine, as a systemd service, or offline, see
[INSTALL.md](INSTALL.md).

**HTTPS (browser mic from another machine):** browsers only allow the microphone on
`https://` or `localhost`.

```bash
uv run src/make_cert.py          # self-signed cert.pem/key.pem for this host's names/IPs
uv run src/main.py --ssl-certfile cert.pem --ssl-keyfile key.pem
```

## API

- `POST /transcribe` takes a multipart file upload (`file`) and returns `{"text": "..."}`.
  It accepts any format ffmpeg decodes (WAV, MP3, browser WebM/Opus, M4A, …).
  `?words=true` adds `"words": [{"word", "start", "end"}]` (seconds, approximate).
  `?format=true` adds `"formatted"`: the same words with digits, punctuation and capitals
  ("Cô sẽ cho 50 tỷ."). It can't fix misheard words, and `text` stays as it is.
  The form field `hotwords` boosts extra words in this recording only (see
  [Loanwords](#loanwords-hotwordstxt)).
- `WS /ws/stream` gives a live preview. Send raw PCM16LE mono 16kHz binary frames. You
  receive `{"text": "..."}` messages, each holding the whole preview so far, about once a
  second. Send the text frame `{"hotwords": ["Phú Mỹ Hưng", "Zalo"]}` at any time to set
  the words to boost from then on. Close the socket when done, then POST the recording to `/transcribe` for the
  final text.
- `GET /health` returns `{"status": "ok", "device": "cpu" | "cuda", "model": "...", "formatting": true}`.
  `formatting` is false when the punctuation model could not be loaded.

Silence or noise returns `""` (a Silero VAD gate filters it out). `text` has no
punctuation and is lowercased by default (`TEXT_CASE`); `formatted` is the readable version.

Formatting uses [CunCAPU](https://huggingface.co/cun-research/CunCAPU) (weights
CC BY-SA 4.0, derived from dragonSwing/vibert-capu), downloaded to `models/punctuation/`.

## Test pages

Served under `/static/`:

- `index.html`: mic test with live preview. **Phone mode** makes the mic sound like a
  phone call (8 kHz G.711, packet loss, noise, clipping) and saves each session.
- `replay.html`: plays recorded calls to the server as if live, then reports how fast
  words show up in the preview, how often shown text changes, and WER against a
  reference transcript. Splits stereo calls into caller and dispatcher, and can run
  many calls at once as a load test.
- `api.html`: API guide with examples.

## Loanwords (hotwords.txt)

The model knows almost no English, so a word like "offline" comes out as
Vietnamese-sounding guesses ("op len"). List the loanwords you need in
[hotwords.txt](hotwords.txt) and restart the server:

```
Zalo                            # boosted during decoding
offline = op len, oplank, oflin # boosted, plus these model outputs replaced with it
offline :3.0                    # optional per-word boost (default HOTWORDS_SCORE)
```

- **Boosting** makes the model spell the word out when the audio is close enough.
- **Aliases** cover words the model hears too differently to spell. To find them,
  transcribe a few real recordings that contain the word and copy what the model writes.
- The output uses the casing written in the file ("Zalo"). Boosting only works with
  `modified_beam_search`; aliases always apply.
- Keep boosts moderate: at a boost of 4 the model started repeating words
  ("zalo zalo").

**Per request:** words that matter for one call only (the caller's street, a name) can be
sent with it, on top of `hotwords.txt` and without a restart:

```bash
curl -F file=@call.wav -F "hotwords=Nguyễn Thị Thập, Phú Mỹ Hưng" http://localhost:8123/transcribe
```

- Separate words with commas or newlines. At most 200 are used, at the default boost;
  aliases and `:3.0` boosts only work in the file.
- Write numbers as words ("Ba Tháng Hai"). Words with digits or symbols can't be boosted;
  `/transcribe` lists them in `skipped_hotwords`, `/ws/stream` only logs how many.
- The output uses the casing you send, so write common words in lowercase.
- Send the list to both `/ws/stream` and `/transcribe`; the server doesn't link the two.

## Configuration

Set env vars directly, or copy [.env.example](.env.example) to `.env` (the run scripts
load it).

| Env var | Default | Description |
|-|-|-|
| `HOST` / `PORT` | `0.0.0.0` / `8123` | Bind address (also `--host`/`--port`) |
| `SSL_CERTFILE` / `SSL_KEYFILE` | blank | Enable HTTPS (also `--ssl-certfile`/`--ssl-keyfile`) |
| `MODEL_DIR` | `models/` | Model directory; a phostt CLI dir (`~/.phostt/models`) works too, plus `silero_vad.onnx` |
| `NUM_THREADS` | `min(4, cpus)` | ONNX Runtime threads per inference |
| `PROVIDER` | `cpu` | `cuda` needs sherpa-onnx's CUDA build; falls back to CPU if it fails to load |
| `DECODING_METHOD` | `modified_beam_search` | Or `greedy_search` (faster, drops more words on short clips) |
| `MAX_ACTIVE_PATHS` | `8` | Beam width for `modified_beam_search` |
| `VAD_THRESHOLD` | `0.3` | Silero speech threshold; 0.5 missed quiet speech in testing |
| `HOTWORDS_FILE` | `hotwords.txt` | Loanword list (see above); missing or empty disables it |
| `HOTWORDS_SCORE` | `2.0` | Default boost per hotword |
| `TEXT_CASE` | `lower` | `lower`, or `upper`/`none` for the model's raw uppercase |
| `FFMPEG_BIN` | bundled | Use a specific ffmpeg instead of the imageio-ffmpeg one |
| `TRANSCRIBE_CHUNK_SECONDS` | `30.0` | `/transcribe`: longer recordings are decoded in pieces split at pauses (a 10 min recording in one piece needs ~29 GB) |
| `STREAM_UPDATE_SECONDS` | `1.0` | `/ws/stream`: minimum new audio before the preview reruns |
| `STREAM_PAUSE_SECONDS` | `0.5` | `/ws/stream`: a pause this long locks in the preview text so far |
| `STREAM_WINDOW_SECONDS` | `15.0` | `/ws/stream`: with no pause, the text is locked in at the quietest point once the window reaches this length |

## Performance

CPU only, 4 threads, beam search: 33s of audio transcribes in ~0.5s (≈60x real time),
and a short clip over HTTP returns in ~0.3s.
