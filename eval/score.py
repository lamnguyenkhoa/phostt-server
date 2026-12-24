"""Score the formatting code against eval/corrections.json. Run: uv run eval/score.py

Uses the saved recognizer text and audio, so it needs only the punctuation model. "tune" clips may
be used to improve the code; "test" clips only to check it, so don't read their mistakes.
The last mark of a clip is ignored, because clips are cut off mid-sentence.
"""
import json
import re
import sys
import unicodedata
import wave
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
import formatting  # noqa: E402
import paths  # noqa: E402

END = {".", "?", "!"}


def tokens(text: str) -> "list[tuple[str, str]]":
    """(word, mark after it) pairs."""
    text = re.sub(r"([.,:?!])(?=[^\W\d])", r"\1 ", unicodedata.normalize("NFC", text))
    pairs = [re.fullmatch(r"(.*?)([.,:;?!]*)", w).groups() for w in text.split()]
    return [(w, mark[:1]) for w, mark in pairs if w]


def matched(a: list, b: list):
    for block in SequenceMatcher(None, a, b, False).get_matching_blocks():
        yield from ((block.a + i, block.b + i) for i in range(block.size))


def formatted(clip: dict, use_audio: bool = True) -> str:
    if not use_audio:
        return formatting.format_text(clip["text"])
    with wave.open(str(HERE / "data" / "audio" / f"{clip['id']}.wav")) as f:
        audio = np.frombuffer(f.readframes(f.getnframes()), np.int16)
        audio = audio[::f.getnchannels()].astype(np.float32) / 32768
        return formatting.format_text(clip["text"], clip["words"], audio, f.getframerate())


def edits(ref: list, hyp: list) -> int:
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        diagonal, row[0] = row[0], i
        for j, h in enumerate(hyp, 1):
            diagonal, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, diagonal + (r != h))
    return row[-1]


def score(pairs) -> str:
    """pairs: (corrected text, server text). F1 counts correctly recognized words only."""
    hits = {name: [0, 0, 0] for name in ("sentence ends", "any mark", "capitals")}
    wrong = total = 0
    for ref_text, hyp_text in pairs:
        ref, hyp = tokens(ref_text), tokens(hyp_text)
        for r_i, h_i in matched([w.lower() for w, _ in ref], [w.lower() for w, _ in hyp]):
            (rw, rm), (hw, hm) = ref[r_i], hyp[h_i]
            found = {"capitals": (rw != rw.lower(), hw != hw.lower())}
            if r_i < len(ref) - 1 and h_i < len(hyp) - 1:
                found["sentence ends"] = (rm in END, hm in END)
                found["any mark"] = (rm != "", hm != "")
            for name, (r, h) in found.items():
                hits[name] = [x + y for x, y in zip(hits[name], (r and h, h, r))]
        ref_words, hyp_words = ([w + m for w, m in t[:-1]] + [t[-1][0]] for t in (ref, hyp))
        wrong += edits(ref_words, hyp_words)
        total += len(ref_words)
    f1 = ", ".join(f"{name} {200 * both / max(1, h + r):.0f}" for name, (both, h, r) in hits.items())
    return f"errors as written {100 * wrong / total:.1f}%, F1: {f1}"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    clips = json.loads((HERE / "data" / "clips.json").read_text(encoding="utf-8"))
    saved = json.loads((HERE / "corrections.json").read_text(encoding="utf-8"))
    if not formatting.load(paths.MODEL_DIR / "punctuation"):
        sys.exit("No punctuation model: run src/download_model.py first")
    for split in ("tune", "test"):
        done = [(saved[c["id"]]["text"], c) for c in clips
                if c["split"] == split and saved.get(c["id"], {}).get("status") == "done"]
        if not done:
            continue
        print(f"{split}: {len(done)} clips")
        print("  plain    ", score((ref, c["text"]) for ref, c in done))
        print("  first    ", score((ref, c["draft"]) for ref, c in done))
        print("  no pauses", score((ref, formatted(c, False)) for ref, c in done))
        print("  now      ", score((ref, formatted(c)) for ref, c in done))
