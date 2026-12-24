"""Readable text from raw recognizer text: digits, then punctuation and capitals."""
import logging
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from numbers_vi import to_digits

logger = logging.getLogger("uvicorn.error")

_punctuator = None


def load(model_dir: Path) -> bool:
    """Load the punctuation model; False (and a warning) when it can't be used."""
    global _punctuator
    _punctuator = None
    try:
        from punctuation import Punctuator  # needs onnxruntime

        punctuator = Punctuator(model_dir)
        punctuator.restore("xin chào")  # fail now, not on a user's request
        _punctuator = punctuator
    except Exception:
        logger.exception("Punctuation model unavailable; ?format=true will return plain text.")
    return ready()


def ready() -> bool:
    return _punctuator is not None


def silence_after(words: "list[dict]", audio: np.ndarray, sample_rate: int) -> "list[float]":
    """Longest silence in seconds between each word's start and the next word's; 0 for the
    last. Quiet means under 6% of the loud parts of the 15 s around it, so a soft speaker
    next to a loud one isn't taken for silence."""
    per_second = 50
    size = sample_rate // per_second
    level = np.sqrt(np.mean(np.square(
        audio[:len(audio) // size * size].reshape(-1, size), dtype=np.float64), axis=1))
    quiet = np.zeros(len(level), bool)
    for i in range(0, len(level), per_second):
        around = level[max(0, i - 7 * per_second):i + 8 * per_second]
        quiet[i:i + per_second] = level[i:i + per_second] < 0.06 * np.percentile(around, 95)
    pauses = []
    for word, following in zip(words, words[1:]):
        longest = run = 0
        # Word times lag the sound a little, hence the extra 8 steps (0.16 s).
        for q in quiet[int(word["start"] * per_second):int(following["start"] * per_second) + 8]:
            run = run + 1 if q else 0
            longest = max(longest, run)
        pauses.append(longest / per_second)
    return pauses + [0.0] * (len(words) > 0)


def _carry_over(pauses: "list[float]", spoken: "list[str]", written: "list[str]") -> "list[float]":
    """Pauses for the written words; digits and hotword fixes can merge several spoken ones."""
    out = [0.0] * len(written)
    for op, a, b, c, d in SequenceMatcher(None, spoken, written, False).get_opcodes():
        if op == "equal":
            out[c:d] = pauses[a:b]
        elif b > a and d > c:
            out[d - 1] = pauses[b - 1]
    return out


def format_text(text: str, words: "list[dict] | None" = None, audio: "np.ndarray | None" = None,
                sample_rate: int = 16000) -> str:
    """The same words with digits, punctuation and capitals. Never raises: a formatting
    problem must not lose a transcript, so it returns the text unchanged instead.
    With words (times) and audio, silences help place the sentence ends."""
    if not text or not ready():
        return text
    try:
        written = to_digits(text)
        if not words or audio is None:
            return _punctuator.restore(written)
        pauses = _carry_over(silence_after(words, audio, sample_rate),
                             [w["word"].lower() for w in words], written.lower().split())
        return _punctuator.restore(written, pauses)
    except Exception:
        logger.exception("Formatting failed; returning plain text.")
        return text
