"""Readable text from raw recognizer text: digits, then punctuation and capitals."""
import logging
from pathlib import Path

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


def format_text(text: str) -> str:
    """The same words with digits, punctuation and capitals. Never raises: a formatting
    problem must not lose a transcript, so it returns the text unchanged instead."""
    if not text or not ready():
        return text
    try:
        return _punctuator.restore(to_digits(text))
    except Exception:
        logger.exception("Formatting failed; returning plain text.")
        return text
