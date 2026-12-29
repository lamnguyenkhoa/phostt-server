"""Vietnamese STT server on phostt's Zipformer-vi RNN-T model.

Drop-in replacement for vietnamese-stt-server: same endpoints, same request/response
shapes (POST /transcribe, WS /ws/stream, GET /health, /static test page), so clients
only need the new host/port.

Inference runs the exact ONNX bundle phostt ships (see download_model.py) through
sherpa-onnx, which phostt's Rust engine is itself ported from. sherpa-onnx has
Windows/Linux/macOS wheels, so the whole server installs with `uv sync` -- no Rust
toolchain, no Docker.
"""
import asyncio
import json
import logging
import mimetypes
import os
import subprocess
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
import sherpa_onnx
from fastapi import FastAPI, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

import formatting
import hotwords
import paths
from download_model import (MODEL_ID, PUNCTUATION_DIR, VAD_FILE, download,
                            download_punctuation, model_present)

MODEL_DIR = Path(os.environ.get("MODEL_DIR") or paths.MODEL_DIR)
SAMPLE_RATE = 16000
# onnxruntime execution provider: "cpu" works everywhere. "cuda" needs the CUDA build
# of sherpa-onnx (see README); the 30M-param int8 model is already ~60x real time on CPU.
PROVIDER = os.environ.get("PROVIDER", "cpu").lower()
NUM_THREADS = int(os.environ.get("NUM_THREADS", str(min(4, os.cpu_count() or 1))))
# The model emits UPPERCASE text; PhoWhisper (the previous server) emitted lowercase.
# "lower" keeps client-visible output close to before; "upper"/"none" leave it as-is.
TEXT_CASE = os.environ.get("TEXT_CASE", "lower").lower()
# "modified_beam_search" costs ~40% more CPU than phostt's "greedy_search" (still ~60x
# real time) and recovers words greedy drops on short, fast clips.
DECODING_METHOD = os.environ.get("DECODING_METHOD", "modified_beam_search")
# Giving sherpa-onnx per-request hotwords in greedy mode kills the whole process.
CAN_BOOST = DECODING_METHOD == "modified_beam_search"
MAX_ACTIVE_PATHS = int(os.environ.get("MAX_ACTIVE_PATHS", "8"))
# Silero VAD speech threshold. The default 0.5 missed real quiet speech in testing.
VAD_THRESHOLD = float(os.environ.get("VAD_THRESHOLD", "0.3"))
# Loanwords to boost and fix (see hotwords.py). Boosting needs modified_beam_search.
HOTWORDS_FILE = Path(os.environ.get("HOTWORDS_FILE") or paths.APP_DIR / "hotwords.txt")
# Default boost per hotword. Around 4 the model started repeating words ("zalo zalo").
HOTWORDS_SCORE = float(os.environ.get("HOTWORDS_SCORE", "2.0"))
# Silence added around each clip before decoding: without the lead-in the encoder tends
# to drop the first word, without the tail the last one.
_PAD_HEAD = np.zeros(SAMPLE_RATE // 2, dtype=np.float32)
_PAD_TAIL = np.zeros(SAMPLE_RATE, dtype=np.float32)
# Live preview (/ws/stream): re-transcribe the in-progress window whenever at least
# STREAM_UPDATE_SECONDS of new audio has arrived. Its text is locked in (and the window
# restarted) at the next pause of STREAM_PAUSE_SECONDS, so words are never cut in half;
# with no pause, at the quietest point once the window reaches STREAM_WINDOW_SECONDS.
# /transcribe decodes recordings longer than this in pieces, split at pauses.
TRANSCRIBE_CHUNK_SECONDS = float(os.environ.get("TRANSCRIBE_CHUNK_SECONDS", "30.0"))
STREAM_UPDATE_SECONDS = float(os.environ.get("STREAM_UPDATE_SECONDS", "1.0"))
STREAM_PAUSE_SECONDS = float(os.environ.get("STREAM_PAUSE_SECONDS", "0.5"))
STREAM_WINDOW_SECONDS = float(os.environ.get("STREAM_WINDOW_SECONDS", "15.0"))


def _ffmpeg_bin() -> str:
    """$FFMPEG_BIN, else the static ffmpeg the imageio-ffmpeg wheel ships (so nothing
    has to be installed on the host), which itself honors $IMAGEIO_FFMPEG_EXE."""
    if os.environ.get("FFMPEG_BIN"):
        return os.environ["FFMPEG_BIN"]
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


FFMPEG_BIN = _ffmpeg_bin()

logger = logging.getLogger("uvicorn.error")

model_state = {}


def _hotword_options() -> dict:
    """Load hotwords.txt: set up alias replacement, and return the recognizer options
    that enable boosting, for the file and for words sent with a request."""
    entries = hotwords.parse(HOTWORDS_FILE) if HOTWORDS_FILE.is_file() else []
    model_state["fix_aliases"] = hotwords.build_replacer(entries)
    if entries:
        logger.info("Hotwords from %s: %s", HOTWORDS_FILE, ", ".join(e.word for e in entries))
    if not CAN_BOOST:
        logger.warning("Hotword boosting needs DECODING_METHOD=modified_beam_search; "
                       "only aliases and casing will apply.")
        return {}
    options = {
        "hotwords_score": HOTWORDS_SCORE,
        "modeling_unit": "bpe",
        "bpe_vocab": str(hotwords.ensure_bpe_vocab(MODEL_DIR)),
    }
    if entries:
        sherpa_file = MODEL_DIR / "hotwords.active.txt"
        hotwords.write_sherpa_file(entries, sherpa_file)
        options["hotwords_file"] = str(sherpa_file)
    return options


def _load_recognizer(provider: str) -> "sherpa_onnx.OfflineRecognizer":
    recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(MODEL_DIR / "encoder.int8.onnx"),
        decoder=str(MODEL_DIR / "decoder.onnx"),
        joiner=str(MODEL_DIR / "joiner.int8.onnx"),
        tokens=str(MODEL_DIR / "tokens.txt"),
        num_threads=NUM_THREADS,
        sample_rate=SAMPLE_RATE,
        decoding_method=DECODING_METHOD,
        max_active_paths=MAX_ACTIVE_PATHS,
        provider=provider,
        **_hotword_options(),
    )
    # Warm up now so a broken provider fails at startup, not on a user's first request.
    _decode(recognizer, np.zeros(SAMPLE_RATE, dtype=np.float32))
    return recognizer


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not model_present(MODEL_DIR):
        logger.info("Model not found in %s; downloading it now.", MODEL_DIR)
        await asyncio.to_thread(download, MODEL_DIR)
    provider = PROVIDER
    try:
        model_state["recognizer"] = _load_recognizer(provider)
    except Exception:
        if provider == "cpu":
            raise
        logger.exception("Failed to load model with provider=%s; falling back to CPU.", provider)
        provider = "cpu"
        model_state["recognizer"] = _load_recognizer(provider)
    model_state["device"] = provider
    logger.info(
        "Model loaded from %s (provider=%s, threads=%d, decoding=%s)",
        MODEL_DIR, provider, NUM_THREADS, DECODING_METHOD,
    )
    try:
        await asyncio.to_thread(download_punctuation, MODEL_DIR)
    except Exception as exc:  # e.g. no internet: only ?format=true is affected
        logger.warning("Could not download the punctuation model: %s", exc)
    await asyncio.to_thread(formatting.load, MODEL_DIR / PUNCTUATION_DIR)
    yield
    model_state.clear()


app = FastAPI(lifespan=lifespan)
# Windows can map .js to text/plain in the registry, and browsers refuse to run an ES
# module served as text/plain.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
app.mount("/static", StaticFiles(directory=str(paths.STATIC_DIR)), name="static")


@app.middleware("http")
async def revalidate_static(request, call_next):
    # The pages are split into several JS modules; a browser mixing cached old files
    # with new ones breaks them. "no-cache" still caches, but checks for changes first.
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


def load_audio(raw_bytes: bytes) -> np.ndarray:
    """Decode arbitrary audio bytes to 16kHz mono float32 via ffmpeg."""
    # A temp file rather than stdin: containers like MP4/M4A need a seekable input.
    src = tempfile.NamedTemporaryFile(suffix=".input", delete=False)
    try:
        src.write(raw_bytes)
        src.close()
        result = subprocess.run(
            [FFMPEG_BIN, "-v", "error", "-i", src.name,
             "-ar", str(SAMPLE_RATE), "-ac", "1", "-f", "s16le", "-"],
            capture_output=True,
        )
        if result.returncode != 0:
            raise HTTPException(status_code=400, detail="Could not decode audio file")
        return np.frombuffer(result.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    finally:
        Path(src.name).unlink(missing_ok=True)


NO_HOTWORDS = hotwords.RequestHotwords()


def _decode_result(recognizer: "sherpa_onnx.OfflineRecognizer", audio: np.ndarray,
                   extra: hotwords.RequestHotwords = NO_HOTWORDS):
    # sherpa-onnx boosts these on top of the ones from hotwords.txt.
    stream = recognizer.create_stream(hotwords=extra.sherpa if CAN_BOOST else None)
    stream.accept_waveform(SAMPLE_RATE, audio)
    recognizer.decode_stream(stream)
    return stream.result


def _decode(recognizer: "sherpa_onnx.OfflineRecognizer", audio: np.ndarray) -> str:
    return _decode_result(recognizer, audio).text.strip()


def _apply_case(text: str) -> str:
    return text.lower() if TEXT_CASE == "lower" else text


def _word_times(result, duration: float) -> "list[dict]":
    """Words with start/end in seconds of the original audio (head padding removed).

    The model stamps each token with the time it was emitted, close to where the word
    starts. A word ends where the next one starts, at most 1 s later so pauses don't
    count. Hotword aliases are not applied here.
    """
    pad = len(_PAD_HEAD) / SAMPLE_RATE
    found = []
    for token, t in zip(result.tokens, result.timestamps):
        if token.startswith((" ", "\u2581")) or not found:
            found.append({"word": "", "start": max(0.0, t - pad)})
        found[-1]["word"] += token.replace("\u2581", " ").strip()
    found = [w for w in found if w["word"]]
    for cur, nxt in zip(found, found[1:] + [None]):
        end = nxt["start"] if nxt else duration
        cur["word"] = _apply_case(cur["word"])
        cur["end"] = round(min(max(end, cur["start"]), cur["start"] + 1.0, duration), 2)
        cur["start"] = round(min(cur["start"], duration), 2)
    return found


def _vad_config(min_silence_seconds: float) -> "sherpa_onnx.VadModelConfig":
    config = sherpa_onnx.VadModelConfig()
    config.silero_vad.model = str(MODEL_DIR / VAD_FILE)
    config.silero_vad.threshold = VAD_THRESHOLD
    config.silero_vad.min_speech_duration = 0.1
    config.silero_vad.min_silence_duration = min_silence_seconds
    # Only real pauses should end a segment, not a length limit.
    config.silero_vad.max_speech_duration = 300.0
    config.sample_rate = SAMPLE_RATE
    return config


def has_speech(audio: np.ndarray) -> bool:
    config = _vad_config(0.1)
    # Stateful, so one per call; it loads in a few ms.
    vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=1)
    window = config.silero_vad.window_size
    for start in range(0, len(audio), window):
        vad.accept_waveform(audio[start:start + window])
        if vad.is_speech_detected():
            return True
    vad.flush()
    return not vad.empty()


def _fix_hotwords(text: str, extra: hotwords.RequestHotwords) -> str:
    """Apply the aliases, and the casing the hotwords were written in."""
    return extra.fix_casing(model_state["fix_aliases"](text))


def transcribe_array(audio: np.ndarray, with_words: bool = False,
                     extra: hotwords.RequestHotwords = NO_HOTWORDS):
    """Text of the clip; with_words=True returns (text, word times) instead.

    Clips longer than TRANSCRIBE_CHUNK_SECONDS are decoded in pieces split at pauses:
    the encoder's memory grows with the square of the length (a 10 min clip asked for
    29 GB).
    """
    bounds = [0, *_long_audio_cuts(audio), len(audio)]
    texts, words = [], []
    for start, end in zip(bounds, bounds[1:]):
        result = _decode_piece(audio[start:end], extra)
        if result is None:
            continue
        texts.append(result.text.strip())
        if with_words:
            offset = start / SAMPLE_RATE
            for w in _word_times(result, (end - start) / SAMPLE_RATE):
                words.append({**w, "start": round(w["start"] + offset, 2), "end": round(w["end"] + offset, 2)})
    text = _fix_hotwords(_apply_case(" ".join(t for t in texts if t)), extra)
    return (text, words) if with_words else text


def _decode_piece(audio: np.ndarray, extra: hotwords.RequestHotwords):
    """sherpa-onnx result for one piece, or None when it holds no speech."""
    # The model never outputs "nothing": silence and noise come back as "ừ". Gate on
    # Silero VAD and return None when it hears no speech. Only a gate -- the whole piece
    # is still decoded, so no context is cut off at segment edges.
    if len(audio) < SAMPLE_RATE // 10 or not has_speech(audio):
        return None
    return _decode_result(model_state["recognizer"],
                          np.concatenate([_PAD_HEAD, audio, _PAD_TAIL]), extra)


def _long_audio_cuts(audio: np.ndarray) -> "list[int]":
    """Where to split a clip longer than TRANSCRIBE_CHUNK_SECONDS: at the quietest
    stretch between a third of the limit and the limit, so each piece ends in a pause.
    Empty for shorter clips. (Energy, not Silero: running the VAD over a 10 min clip
    took 27 s, three times the decoding itself.)"""
    max_len = int(TRANSCRIBE_CHUNK_SECONDS * SAMPLE_RATE)
    cuts, start = [], 0
    while len(audio) - start > max_len:
        start += _quietest_point(audio[start:start + max_len], max_len // 3, max_len)
        cuts.append(start)
    return cuts


@app.post("/transcribe")
async def transcribe(file: UploadFile, words: bool = False, format: bool = False,
                     request_hotwords: str = Form("", alias="hotwords")):
    """words=true adds per-word start/end times: {"text", "words": [{word, start, end}]}.
    format=true adds "formatted": the text with digits, punctuation and capitals.
    The form field "hotwords" lists words to boost in this recording only, separated by
    commas or newlines; ones that can't be used come back in "skipped_hotwords"."""
    extra = hotwords.RequestHotwords(request_hotwords)
    raw_bytes = await file.read()
    # Run decode + inference off the event loop so live-preview sockets stay responsive.
    audio = await asyncio.to_thread(load_audio, raw_bytes)
    text, word_times = await asyncio.to_thread(transcribe_array, audio, True, extra)
    response = {"text": text}
    if extra.skipped:
        response["skipped_hotwords"] = extra.skipped
    if words:
        response["words"] = word_times
    if format:
        # The rules and the model expect lowercase, whatever TEXT_CASE is; the aliases
        # then put back the casing the hotwords were written in ("Zalo").
        plain = _fix_hotwords(text.lower(), extra)
        response["formatted"] = await asyncio.to_thread(
            formatting.format_text, plain, word_times, audio, SAMPLE_RATE)
    return response


class _PauseFinder:
    """Finds pauses of at least STREAM_PAUSE_SECONDS in one socket's audio stream.

    Fed only new audio; positions are sample offsets from the start of the stream.
    Silero reports a stretch of speech once the pause after it is long enough, so a
    pause shows up about STREAM_PAUSE_SECONDS after it starts.
    """

    def __init__(self):
        self.restart(0)

    def restart(self, position: int) -> None:
        """Start over at a lock-in point. The detector keeps audio from the last pause
        on, so without a restart its buffer would grow for the whole call."""
        self.vad = sherpa_onnx.VoiceActivityDetector(
            _vad_config(STREAM_PAUSE_SECONDS), buffer_size_in_seconds=STREAM_WINDOW_SECONDS + 10)
        self.base = self.fed = position
        self.cuts: "list[int]" = []

    def feed(self, audio: np.ndarray) -> None:
        if len(audio):
            self.vad.accept_waveform(audio)
            self.fed += len(audio)
        while not self.vad.empty():
            segment = self.vad.front
            # Cut just after the speech ends: inside the pause, before the next word.
            self.cuts.append(self.base + segment.start + len(segment.samples) + _PAUSE_CUT_OFFSET)
            self.vad.pop()

    def take_cut(self, window_start: int, window_len: int) -> "int | None":
        """The latest pause that leaves at least _MIN_LOCK_SAMPLES to lock in, relative
        to the window, or None."""
        usable = [c - window_start for c in self.cuts
                  if _MIN_LOCK_SAMPLES <= c - window_start <= window_len]
        return max(usable) if usable else None


# Lock in at least this much audio at a pause, so a lone "dạ" waits for more context.
_MIN_LOCK_SAMPLES = SAMPLE_RATE
_PAUSE_CUT_OFFSET = SAMPLE_RATE // 10


def _quietest_point(audio: np.ndarray, lo: int, hi: int) -> int:
    """Middle of the quietest 300 ms of audio[lo:hi], in samples. 300 ms of quiet is a
    pause between words; a shorter dip can be the silence inside a consonant."""
    frame = SAMPLE_RATE // 100  # 10 ms
    span = 30                   # frames: 300 ms
    first, last = lo // frame, min(hi, len(audio)) // frame
    if last - first < span:
        return (lo + min(hi, len(audio))) // 2
    energy = (audio[first * frame:last * frame].reshape(-1, frame) ** 2).mean(axis=1)
    smoothed = np.convolve(energy, np.ones(span) / span, mode="valid")
    return (first + int(np.argmin(smoothed)) + span // 2) * frame


def _preview_pass(pauses: _PauseFinder, window: np.ndarray, window_start: int,
                  extra: hotwords.RequestHotwords):
    """One preview pass: (samples to lock in, their text, text of the rest).

    Text is locked in at a pause, so no word is split. Without a pause the window
    grows until STREAM_WINDOW_SECONDS, then it is cut at its quietest point.
    """
    pauses.feed(window[pauses.fed - window_start:])
    cut = pauses.take_cut(window_start, len(window))
    if cut is None and len(window) >= STREAM_WINDOW_SECONDS * SAMPLE_RATE:
        # Second half of the window, leaving out the last 0.5 s (likely mid-word).
        cut = _quietest_point(window, len(window) // 2, len(window) - SAMPLE_RATE // 2)
    if cut is None:
        return 0, "", transcribe_array(window, extra=extra)
    pauses.restart(window_start + cut)
    return (cut, transcribe_array(window[:cut], extra=extra),
            transcribe_array(window[cut:], extra=extra))


def _parse_stream_hotwords(message: str) -> "hotwords.RequestHotwords | None":
    """Hotwords from a /ws/stream text message, or None if it isn't a valid one. A bad
    message must not end a live call, so it is only logged (without its content)."""
    try:
        value = json.loads(message)["hotwords"]
        if isinstance(value, list):
            value = "\n".join(value)
        extra = hotwords.RequestHotwords(value)
    except (ValueError, KeyError, TypeError):
        logger.warning('Ignored a /ws/stream text message: expected {"hotwords": ["...", ...]}')
        return None
    if extra.skipped:
        logger.warning("Skipped %d hotwords sent to /ws/stream", len(extra.skipped))
    return extra


@app.websocket("/ws/stream")
async def stream(websocket: WebSocket):
    """Live preview transcription, meant to run alongside a client-side recording.

    The client sends raw PCM16LE mono 16kHz audio as binary frames and closes the socket
    when done. The server replies with {"text": "..."} -- the full preview so far, which
    replaces the previous one. A text frame {"hotwords": ["...", ...]} sets the words to
    boost from then on, replacing the previous list; text already locked in keeps its
    words. Only one inference runs at a time per socket; audio that
    arrives meanwhile is picked up by the next pass, so a slow device just updates less
    often instead of falling behind.
    """
    await websocket.accept()
    update_samples = int(STREAM_UPDATE_SECONDS * SAMPLE_RATE)
    window = np.empty(0, dtype=np.float32)  # audio since the last commit
    window_start = 0                        # stream position of window[0], in samples
    committed: "list[str]" = []
    extra = NO_HOTWORDS
    pauses = _PauseFinder()
    audio_arrived = asyncio.Event()

    async def preview_loop():
        nonlocal window, window_start
        transcribed_len = 0
        while True:
            await audio_arrived.wait()
            audio_arrived.clear()
            if len(window) - transcribed_len < update_samples:
                continue
            snapshot = window
            transcribed_len = len(snapshot)
            cut, locked_text, text = await asyncio.to_thread(
                _preview_pass, pauses, snapshot, window_start, extra)
            if cut:
                if locked_text:
                    committed.append(locked_text)
                # The receiver only ever appends, so slicing the current window keeps
                # audio that arrived during the pass.
                window = window[cut:]
                window_start += cut
                transcribed_len = len(snapshot) - cut
            await websocket.send_json({"text": " ".join(committed + [text]).strip()})

    preview_task = asyncio.create_task(preview_loop())
    try:
        while not preview_task.done():
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("bytes"):
                pcm16 = np.frombuffer(message["bytes"], dtype=np.int16)
                window = np.concatenate([window, pcm16.astype(np.float32) / 32768.0])
                audio_arrived.set()
            elif message.get("text"):
                extra = _parse_stream_hotwords(message["text"]) or extra
    except WebSocketDisconnect:
        pass
    finally:
        preview_task.cancel()


@app.get("/health")
async def health():
    return {"status": "ok", "device": model_state.get("device", PROVIDER), "model": MODEL_ID,
            "formatting": formatting.ready()}


if __name__ == "__main__":
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8123")))
    # HTTPS: browsers only allow the web page's mic access on https:// (or localhost).
    # make_cert.py creates a self-signed pair.
    parser.add_argument("--ssl-certfile", default=os.environ.get("SSL_CERTFILE") or None)
    parser.add_argument("--ssl-keyfile", default=os.environ.get("SSL_KEYFILE") or None)
    args = parser.parse_args()

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        ssl_certfile=args.ssl_certfile,
        ssl_keyfile=args.ssl_keyfile,
    )
