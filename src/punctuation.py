"""Punctuation and capitals with CunCAPU (https://huggingface.co/cun-research/CunCAPU).

Implements the model's docs/ONNX_CONTRACT.md: one label pair per word, "which mark
follows" and "which case". Words are never added, removed or respelled.
"""
import hashlib
import json
import unicodedata
from pathlib import Path

import numpy as np
import onnxruntime

MARKS = ["", ",", ".", ":", "?", "!"]
# Spoken fillers the model likes to capitalize mid-sentence, as if "á" were Asia.
FILLERS = {"á", "à", "ạ", "ờ", "ừ", "ấy"}
ASIA_BEFORE, ASIA_AFTER = {"châu", "đông", "nam", "bắc", "tây", "trung"}, {"châu", "âu", "đông", "rập"}
# After a silence this long (seconds) a sentence end is more likely. Tuned with
# eval/score.py on conversational clips; 0.1-0.3 s all helped.
PAUSE_SECONDS, PAUSE_BONUS = 0.2, 2.0
SENTENCE_ENDS = [MARKS.index(m) for m in ".?!"]
MAX_CHARS = 16
WINDOW, STEP, MARGIN = 512, 256, 128  # words; each kept label has 128 words of context


def _apply_case(word: str, label: int) -> str:
    return [word, word.capitalize(), word.upper(), word[0] + word[1:].capitalize(),
            word[:-1].upper() + word[-1]][label]


class Punctuator:
    def __init__(self, model_dir: Path):
        vocab = json.loads((model_dir / "vocab.json").read_text(encoding="utf-8"))
        self.words, self.chars = vocab["syll"], vocab["chars"]
        self.buckets = int(vocab.get("hash_buckets", 4096))
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(
            str(model_dir / "cun-capu.onnx"), options, providers=["CPUExecutionProvider"])

    def _word_id(self, word: str) -> int:
        if word in self.words:
            return self.words[word]
        digest = hashlib.blake2b(word.encode("utf-8"), digest_size=8).digest()
        return 1 + len(self.words) + int.from_bytes(digest, "little") % self.buckets

    def _labels(self, words: "list[str]", pauses=None):
        n = len(words)
        char_ids = np.zeros((1, n, MAX_CHARS), np.int64)
        char_mask = np.zeros((1, n, MAX_CHARS), np.float32)
        feats = np.zeros((1, n, 4), np.float32)
        lowered = [w.lower() for w in words]
        for i, (word, low) in enumerate(zip(words, lowered)):
            for j, ch in enumerate(low[:MAX_CHARS]):
                char_ids[0, i, j] = self.chars.get(ch, 0)
                char_mask[0, i, j] = 1
            feats[0, i] = (any(c.isdigit() for c in word), any(not c.isalnum() for c in low),
                           word[:1].isupper() and word[1:] == low[1:],
                           len(word) > 1 and word.isupper())
        marks, cases = self.session.run(["punct_logits", "case_logits"], {
            "syll_ids": np.array([[self._word_id(w) for w in lowered]], np.int64),
            "char_ids": char_ids, "char_mask": char_mask, "feats": feats,
            "mask": np.ones((1, n, 1), np.float32)})
        marks = marks[0].copy()
        if pauses is not None:
            after_pause = np.flatnonzero(np.asarray(pauses) >= PAUSE_SECONDS)
            marks[np.ix_(after_pause, SENTENCE_ENDS)] += PAUSE_BONUS
        return marks.argmax(-1), cases[0].argmax(-1)

    def labels(self, words: "list[str]", pauses=None):
        """(mark label, case label) arrays for any number of words."""
        n = len(words)
        marks, cases = np.zeros(n, int), np.zeros(n, int)
        start = 0
        while True:
            end = min(start + WINDOW, n)
            m, c = self._labels(words[start:end], None if pauses is None else pauses[start:end])
            keep = 0 if start == 0 else MARGIN  # later windows overwrite the overlap
            marks[start + keep:end], cases[start + keep:end] = m[keep:], c[keep:]
            if end == n:
                return marks, cases
            start += STEP

    def restore(self, text: str, pauses=None) -> str:
        """pauses: seconds of silence after each word of text, if known."""
        words = unicodedata.normalize("NFC", text).split()
        if not words:
            return ""
        marks, cases = self.labels([w.rstrip("%") or w for w in words], pauses)
        out, sentence_start = [], True
        for i, (word, mark, case) in enumerate(zip(words, marks, cases)):
            if word in FILLERS and not (word == "á" and (
                    words[max(i - 1, 0)] in ASIA_BEFORE or words[min(i + 1, len(words) - 1)] in ASIA_AFTER)):
                case = 0
            # Leave numbers and words that already have capitals ("Zalo") as they are.
            if word == word.lower() and not any(c.isdigit() for c in word):
                word = _apply_case(word, case)
                if sentence_start:
                    word = word[0].upper() + word[1:]
            out.append(word + MARKS[mark])
            sentence_start = MARKS[mark] in (".", "?", "!")
        return " ".join(out)
