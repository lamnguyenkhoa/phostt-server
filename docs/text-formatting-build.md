# Build plan: `?format=true` (punctuation, capitals and digits)

Status: built 2026-12-23, except the offline bundle and Linux checks in step 6. Written 2026-12-23 against commit `777da6a`. For the coding agent
(or person) implementing it in this repo; everything needed is in this file. The reasons
behind the design are in [text-formatting-plan.md](text-formatting-plan.md).

## Goal

`POST /transcribe?format=true` adds a readable version of the transcript:

```json
{"text": "cô sẽ cho năm chục tỷ", "formatted": "Cô sẽ cho 50 tỷ."}
```

```
speech model -> text (unchanged) -> lowercase -> hotword casing -> digits (rules) -> CunCAPU -> formatted
```

The code below was run on this repo's code on Windows with Python 3.12. Use it as written,
and keep the tests passing if you change it.

## Rules

- `text`, `words` and `/ws/stream` must not change. Existing clients depend on them.
- Formatting never adds, removes or respells a word, apart from turning numbers into digits.
- A formatting problem never fails a request or stops the server from starting. Fall back to
  plain text and log it.
- **Don't add the new files to `MODEL_FILES` in `download_model.py`.** `model_present()` would
  then return false on every existing install, download the 75 MB speech model again, and stop
  offline machines from starting.
- Some files here use CRLF line endings. Make the diffs below as normal edits and keep each
  file's line endings; `git apply` may reject them.
- Don't commit anything in `models/` (already in `.gitignore`).

## Step 1: digits

Create `src/numbers_vi.py`:

```python
"""Vietnamese spoken numbers to digits: "năm chục tỷ" -> "50 tỷ".

Rules only, and cautious: words like "năm" (five/year), "một" (one/a) and "không"
(zero/not) are left alone unless the words around them make the number clear.
Input is lowercase text without punctuation, as the speech model writes it.
"""
UNITS = {"không": 0, "một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5, "sáu": 6,
         "bảy": 7, "bẩy": 7, "tám": 8, "chín": 9}
# Last digit after "mười"/"mươi". No "năm": 15 is "mười lăm", "mười năm" is ten years.
LAST = {"một": 1, "mốt": 1, "hai": 2, "ba": 3, "bốn": 4, "tư": 4, "lăm": 5, "nhăm": 5,
        "sáu": 6, "bảy": 7, "bẩy": 7, "tám": 8, "chín": 9}
SCALES = {"nghìn": 10**3, "ngàn": 10**3, "triệu": 10**6, "tỷ": 10**9, "tỉ": 10**9}
CUE_BEFORE = {"ngày", "mùng", "mồng", "tháng", "số", "quận"}
CUE_AFTER = {"giờ", "phút", "giây", "tuổi"}
YEAR_WORDS = {"nay", "ngoái", "sau", "trước", "tới", "qua"}  # "năm nay" = this year


def _at(w, i):
    return w[i] if 0 <= i < len(w) else ""


def _tens(w, i):
    """10-99 starting at w[i], as (value, next index), or None."""
    a, b, c = _at(w, i), _at(w, i + 1), _at(w, i + 2)
    if a == "mười":
        return (10 + LAST[b], i + 2) if b in LAST and b not in ("mốt", "tư") else (10, i + 1)
    if UNITS.get(a, 0) == 0:
        return None
    if b == "chục":
        return UNITS[a] * 10, i + 2
    if b == "mươi":
        return (UNITS[a] * 10 + LAST[c], i + 3) if c in LAST else (UNITS[a] * 10, i + 2)
    # Short forms: "năm mốt" = 51. "tư" only before a cue ("ba tư" is also Persia).
    if UNITS[a] > 1 and (b in ("mốt", "lăm", "nhăm") or b == "tư" and _cue_after(w, i + 2)):
        return UNITS[a] * 10 + LAST[b], i + 2
    return None


def _below_1000(w, i):
    if _at(w, i) in UNITS and _at(w, i + 1) == "trăm":
        value, i = UNITS[w[i]] * 100, i + 2
        if _at(w, i) in ("linh", "lẻ") and _at(w, i + 1) in {**UNITS, "tư": 4}:
            return value + {**UNITS, "tư": 4}[w[i + 1]], i + 2
        rest = _tens(w, i)
        return (value + rest[0], rest[1]) if rest else (value, i)
    return _tens(w, i) or ((UNITS[w[i]], i + 1) if _at(w, i) in UNITS else None)


def _digit_pair(w, i):
    """"hai hai" -> 22 when exactly two number words stand together, else None."""
    if _at(w, i) in UNITS and _at(w, i + 1) in UNITS and _at(w, i + 2) not in {
            *UNITS, "mươi", "trăm", "chục", *SCALES}:
        return UNITS[w[i]] * 10 + UNITS[w[i + 1]]
    return None


def _short_year(w, i):
    """2000-2099 said without all its words: "hai nghìn hai hai" or, after "năm",
    "hai không hai hai" / "hai không mười một". (value, next index) or None."""
    if w[i:i + 2] not in (["hai", "nghìn"], ["hai", "ngàn"]) and not (
            w[i:i + 2] == ["hai", "không"] and _at(w, i - 1) == "năm"):
        return None
    if _digit_pair(w, i + 2):
        return 2000 + _digit_pair(w, i + 2), i + 4
    tens = _tens(w, i + 2) if w[i + 1] == "không" else None
    return (2000 + tens[0], tens[1]) if tens else None


def _number(w, i):
    """The number starting at w[i]: (value or None if unclear, next index), or None."""
    year = _short_year(w, i)
    if year:
        return year
    total, j, last = 0, i, None
    while True:
        if last == 1000 and _at(w, j) in UNITS and _at(w, j + 1) == "trăm":
            pair = _digit_pair(w, j + 2)                    # một nghìn chín trăm sáu bảy = 1967
            if pair is not None:
                return total + UNITS[w[j]] * 100 + pair, j + 4
        group = _below_1000(w, j)
        if last == 1000 and _at(w, j) in ("linh", "lẻ") and _at(w, j + 1) in UNITS:
            return total + UNITS[w[j + 1]], j + 2           # hai nghìn linh năm = 2005
        if not group:
            break
        value, k = group
        scale = SCALES.get(_at(w, k))
        if scale == 1000 and SCALES.get(_at(w, k + 1)) == 10**9:
            scale, k = 10**12, k + 1                        # nghìn tỷ
        if scale and (last is None or scale < last):
            total, j, last = total + value * scale, k + 1, scale
            continue
        if last is None:
            return value, k
        if last == 1000 and (value >= 10 or _at(w, j + 1) == "trăm"):
            return total + value, k
        if value and k == j + 1:
            return None, k                                  # "một triệu hai" = 1,2 triệu?
        break
    if last is None:
        return None
    return (None, j + 1) if _at(w, j) == "rưỡi" else (total, j)


def _format(n):
    for scale, name in ((10**12, "nghìn tỷ"), (10**9, "tỷ"), (10**6, "triệu")):
        if n >= scale and n % (scale // 10) == 0:
            whole, tenth = divmod(n // (scale // 10), 10)
            return f"{whole}{f',{tenth}' if tenth else ''} {name}"
    return f"{n:,}".replace(",", ".") if n >= 10000 else str(n)


def _cue_after(w, i):
    return _at(w, i) in CUE_AFTER or w[i:i + 2] == ["phần", "trăm"]


def _single_is_number(w, i):
    """Is the lone number word w[i] ("năm", "ba", ...) really a number here?"""
    word, prev, nxt = w[i], _at(w, i - 1), _at(w, i + 1)
    if word == "năm" and nxt in YEAR_WORDS:
        return False
    if _cue_after(w, i + 1):
        return word != "không" or nxt in ("giờ", "phần")
    if prev not in CUE_BEFORE or word == "không" or nxt == "lần":
        return False
    if nxt in UNITS and nxt != "năm":  # "số ba tám": digits read out, too unclear
        return False
    # "ngày một tăng" = increasingly; "số năm" = number of years.
    return (prev, word) not in {("ngày", "một"), ("số", "năm")}


def _decimals(w, i):
    """Digits after "phẩy": "hai mươi ba" -> "23", "không năm" -> "05"."""
    j = i
    while _at(w, j) in UNITS:
        j += 1
    if j - i >= 2 and _at(w, j) not in ("mươi", "trăm"):
        return "".join(str(UNITS[x]) for x in w[i:j]), j
    group = _below_1000(w, i)
    return (str(group[0]), group[1]) if group else None


def to_digits(text: str) -> str:
    w, out, i = text.split(), [], 0
    while i < len(w):
        j = i
        while _at(w, j) in UNITS:
            j += 1
        year_next = w[i] == "năm" and _short_year(w, i + 1)  # năm hai không hai hai
        if j - i >= 5 and not year_next and _at(w, j) not in {"mươi", "trăm", "chục", *SCALES}:
            out.append("".join(str(UNITS[x]) for x in w[i:j]))  # phone number, code
            i = j
            continue
        if _at(w, i) == "tư" and _at(w, i - 1) == "tháng":
            out.append("4")
            i += 1
            continue
        found = _number(w, i)
        if not found:
            out.append(w[i])
            i += 1
            continue
        value, j = found
        decimals = _decimals(w, j + 1) if _at(w, j) == "phẩy" else None
        lone = j - i == 1 and w[i] in UNITS
        if value is None or lone and not decimals and not _single_is_number(w, i):
            out += w[i:j]
            i = j
            continue
        shown = _format(value)
        if decimals:
            shown, j = f"{value},{decimals[0]}", decimals[1]
        if w[j:j + 2] == ["phần", "trăm"]:
            shown, j = shown + "%", j + 2
        out.append(shown)
        i = j
    return " ".join(out)
```

Create `tests/conftest.py`:

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
```

Create `tests/test_numbers_vi.py`:

```python
import pytest

from numbers_vi import to_digits

CASES = [
    ("năm chục tỷ sau khi điều tra", "50 tỷ sau khi điều tra"),
    ("chín mươi sáu tỷ", "96 tỷ"),
    ("ba mươi mốt nghìn tỷ", "31 nghìn tỷ"),
    ("một triệu hai trăm nghìn", "1,2 triệu"),
    ("hai triệu ba trăm năm mươi nghìn", "2.350.000"),
    ("hai trăm năm mươi nghìn đồng", "250.000 đồng"),
    ("gần một nghìn bẩy trăm", "gần 1700"),
    ("một nghìn chín trăm tám mươi tư", "1984"),
    ("năm hai nghìn không trăm linh hai", "năm 2002"),
    ("năm hai nghìn không trăm hai mươi sáu", "năm 2026"),
    ("hai nghìn linh năm", "2005"),
    ("một trăm linh năm", "105"),
    ("năm hai nghìn hai hai", "năm 2022"),
    ("năm hai không hai hai", "năm 2022"),
    ("năm hai nghìn không trăm hai hai", "năm 2022"),
    ("một nghìn chín trăm sáu bảy", "1967"),
    ("nghị định số ba tám", "nghị định số ba tám"),
    ("năm hai không mười một", "năm 2011"),
    ("hai nghìn hai trăm người", "2200 người"),
    ("ngày hai mươi tháng năm năm hai nghìn không trăm hai mươi sáu", "ngày 20 tháng 5 năm 2026"),
    ("mùng bảy tháng chín", "mùng 7 tháng 9"),
    ("tháng tư năm ngoái", "tháng 4 năm ngoái"),
    ("sáu giờ ba mươi", "6 giờ 30"),
    ("bốn mươi lăm phần trăm", "45%"),
    ("năm mốt phần trăm", "51%"),
    ("hai mươi mốt phẩy năm độ", "21,5 độ"),
    ("tám mươi phẩy hai mươi ba", "80,23"),
    ("hai phẩy năm triệu", "2,5 triệu"),
    ("năm phẩy không năm phần trăm", "5,05%"),
    ("số không chín một hai ba bốn năm sáu bảy tám", "số 0912345678"),
    ("quận ba", "quận 3"),
    ("năm mười chín tuổi", "năm 19 tuổi"),
    ("mười năm sau", "10 năm sau"),
    ("hai mươi năm trước", "20 năm trước"),
    ("mười lăm năm", "15 năm"),
    ("một viên kim cương", "một viên kim cương"),
    ("tôi không tin cô", "tôi không tin cô"),
    ("ba tôi năm nay", "ba tôi năm nay"),
    ("hai ba người", "hai ba người"),
    ("thứ tư tuần sau", "thứ tư tuần sau"),
    ("ngày một tăng", "ngày một tăng"),
    ("số năm kinh nghiệm", "số năm kinh nghiệm"),
    ("một tháng hai lần", "một tháng hai lần"),
    ("tháng năm nay", "tháng năm nay"),
    ("trăm năm", "trăm năm"),
    ("hàng nghìn người", "hàng nghìn người"),
    ("một triệu hai", "một triệu hai"),
    ("hai triệu rưỡi", "hai triệu rưỡi"),
    ("một là hội doanh nghiệp hai là hội kim hoàn", "một là hội doanh nghiệp hai là hội kim hoàn"),
]


@pytest.mark.parametrize("spoken, written", CASES)
def test_to_digits(spoken, written):
    assert to_digits(spoken) == written


def test_empty():
    assert to_digits("") == ""
```

Add the dependencies for all the steps:

```diff
--- a/pyproject.toml
+++ b/pyproject.toml
@@ -13,8 +13,12 @@
     "sherpa-onnx-core==1.13.8",
     "numpy",
     "imageio-ffmpeg",
+    "onnxruntime",  # punctuation model; sherpa-onnx has its own private copy
     "cryptography",
 ]
 
+[dependency-groups]
+dev = ["pytest", "httpx"]
+
 [tool.uv]
 package = false
```

Then run:

```bash
uv lock
uv sync
uv run pytest tests/test_numbers_vi.py
```

Expected: all pass. Check that `uv lock` left `sherpa-onnx` and `sherpa-onnx-core` at 1.13.8.

## Step 2: download the punctuation model

```diff
--- a/src/download_model.py
+++ b/src/download_model.py
@@ -87,5 +87,37 @@
     return model_dir
 
 
+# Punctuation and capitals for /transcribe?format=true (weights: CC BY-SA 4.0, so
+# MODEL_LICENSE.md must travel with them).
+PUNCTUATION_DIR = "punctuation"
+PUNCTUATION_URL = ("https://huggingface.co/cun-research/CunCAPU/resolve/"
+                   "003140e6a1d7cc6b1ec18ccc69c5c1961ac750c9/")
+PUNCTUATION_FILES = {  # name -> SHA-256
+    "cun-capu.onnx": "99b0e6bf45ff0e536e0d2d47056e80382e5462340ad7a4d5fb8fedfcc1f5946e",
+    "vocab.json": "e9bc783a336ec9396e20891bd877b1a35d41db51d8434b20f946117e5660de7f",
+    "MODEL_LICENSE.md": None,
+}
+
+
+def download_punctuation(model_dir: Path = paths.MODEL_DIR) -> Path:
+    """Fetch the ~6 MB punctuation model into model_dir/punctuation if it is missing."""
+    dest = model_dir / PUNCTUATION_DIR
+    dest.mkdir(parents=True, exist_ok=True)
+    for name, sha256 in PUNCTUATION_FILES.items():
+        if (dest / name).is_file():
+            continue
+        print(f"Downloading {PUNCTUATION_URL}{name} ...")
+        with urllib.request.urlopen(PUNCTUATION_URL + name, timeout=15) as resp:
+            data = resp.read()
+        if sha256 and hashlib.sha256(data).hexdigest() != sha256:
+            raise RuntimeError(f"Checksum mismatch for {name}")
+        part = dest / (name + ".part")
+        part.write_bytes(data)
+        part.replace(dest / name)
+    return dest
+
+
 if __name__ == "__main__":
-    download(Path(sys.argv[1]) if len(sys.argv) > 1 else paths.MODEL_DIR)
+    target = Path(sys.argv[1]) if len(sys.argv) > 1 else paths.MODEL_DIR
+    download(target)
+    download_punctuation(target)
```

Then run `uv run src/download_model.py`. Expected: `models/punctuation/` holds `cun-capu.onnx`,
`vocab.json` and `MODEL_LICENSE.md`, and the speech model is not downloaded again.

## Step 3: punctuation and capitals

Create `src/punctuation.py`:

```python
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

    def _labels(self, words: "list[str]"):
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
        return marks[0].argmax(-1), cases[0].argmax(-1)

    def labels(self, words: "list[str]"):
        """(mark label, case label) arrays for any number of words."""
        n = len(words)
        marks, cases = np.zeros(n, int), np.zeros(n, int)
        start = 0
        while True:
            end = min(start + WINDOW, n)
            m, c = self._labels(words[start:end])
            keep = 0 if start == 0 else MARGIN  # later windows overwrite the overlap
            marks[start + keep:end], cases[start + keep:end] = m[keep:], c[keep:]
            if end == n:
                return marks, cases
            start += STEP

    def restore(self, text: str) -> str:
        words = unicodedata.normalize("NFC", text).split()
        if not words:
            return ""
        marks, cases = self.labels([w.rstrip("%") or w for w in words])
        out, sentence_start = [], True
        for word, mark, case in zip(words, marks, cases):
            # Leave numbers and words that already have capitals ("Zalo") as they are.
            if word == word.lower() and not any(c.isdigit() for c in word):
                word = _apply_case(word, case)
                if sentence_start:
                    word = word[0].upper() + word[1:]
            out.append(word + MARKS[mark])
            sentence_start = MARKS[mark] in (".", "?", "!")
        return " ".join(out)
```

Create `src/formatting.py`:

```python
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
```

Create `tests/test_formatting.py`:

```python
import re

import pytest

import formatting
import paths

MODEL = paths.MODEL_DIR / "punctuation"
needs_model = pytest.mark.skipif(not (MODEL / "cun-capu.onnx").is_file(),
                                 reason="run src/download_model.py first")


@pytest.fixture
def loaded():
    assert formatting.load(MODEL)


@needs_model
def test_formats(loaded):
    assert formatting.format_text("hà nội là thủ đô của việt nam") == "Hà Nội là thủ đô của Việt Nam."
    assert formatting.format_text("bốn mươi lăm phần trăm đúng không") == "45% đúng không?"


@needs_model
def test_keeps_hotword_casing(loaded):
    assert "Zalo" in formatting.format_text("gửi qua Zalo cho tôi nhé")


@needs_model
def test_long_text_keeps_every_word(loaded):
    text = " ".join(["tôi không tin vào lời nói của cô ấy khi điều tra ra"] * 120)  # 3 windows
    out = [re.sub(r"[.,:?!]$", "", w).lower() for w in formatting.format_text(text).split()]
    assert out == text.split()


@needs_model
def test_windows_match_a_single_pass(loaded):
    words = ("hôm nay trời đẹp quá chúng ta đi chơi nhé anh nam ở hà nội nói vậy " * 80).split()
    single, windowed = formatting._punctuator._labels(words), formatting._punctuator.labels(words)
    assert (single[0] == windowed[0]).all() and (single[1] == windowed[1]).all()


def test_missing_model_returns_plain_text(tmp_path):
    assert not formatting.load(tmp_path)
    assert formatting.format_text("năm chục tỷ") == "năm chục tỷ"


def test_failure_returns_plain_text(monkeypatch):
    class Broken:
        def restore(self, text):
            raise RuntimeError("boom")

    monkeypatch.setattr(formatting, "_punctuator", Broken())
    assert formatting.format_text("xin chào") == "xin chào"
```

Then run `uv run pytest tests/test_formatting.py`. Expected: all pass, none skipped.

## Step 4: the API

```diff
--- a/src/main.py
+++ b/src/main.py
@@ -23,9 +23,11 @@
 from fastapi import FastAPI, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
 from fastapi.staticfiles import StaticFiles
 
+import formatting
 import hotwords
 import paths
-from download_model import MODEL_ID, VAD_FILE, download, model_present
+from download_model import (MODEL_ID, PUNCTUATION_DIR, VAD_FILE, download,
+                            download_punctuation, model_present)
 
 MODEL_DIR = Path(os.environ.get("MODEL_DIR") or paths.MODEL_DIR)
 SAMPLE_RATE = 16000
@@ -140,6 +142,11 @@
         "Model loaded from %s (provider=%s, threads=%d, decoding=%s)",
         MODEL_DIR, provider, NUM_THREADS, DECODING_METHOD,
     )
+    try:
+        await asyncio.to_thread(download_punctuation, MODEL_DIR)
+    except Exception as exc:  # e.g. no internet: only ?format=true is affected
+        logger.warning("Could not download the punctuation model: %s", exc)
+    await asyncio.to_thread(formatting.load, MODEL_DIR / PUNCTUATION_DIR)
     yield
     model_state.clear()
 
@@ -289,15 +296,22 @@
 
 
 @app.post("/transcribe")
-async def transcribe(file: UploadFile, words: bool = False):
-    """words=true adds per-word start/end times: {"text", "words": [{word, start, end}]}."""
+async def transcribe(file: UploadFile, words: bool = False, format: bool = False):
+    """words=true adds per-word start/end times: {"text", "words": [{word, start, end}]}.
+    format=true adds "formatted": the text with digits, punctuation and capitals."""
     raw_bytes = await file.read()
     # Run decode + inference off the event loop so live-preview sockets stay responsive.
     audio = await asyncio.to_thread(load_audio, raw_bytes)
-    if not words:
-        return {"text": await asyncio.to_thread(transcribe_array, audio)}
     text, word_times = await asyncio.to_thread(transcribe_array, audio, True)
-    return {"text": text, "words": word_times}
+    response = {"text": text}
+    if words:
+        response["words"] = word_times
+    if format:
+        # The rules and the model expect lowercase, whatever TEXT_CASE is; the aliases
+        # then put back the casing from hotwords.txt ("Zalo").
+        plain = model_state["fix_aliases"](text.lower())
+        response["formatted"] = await asyncio.to_thread(formatting.format_text, plain)
+    return response
 
 
 class _PauseFinder:
@@ -429,7 +443,8 @@
 
 @app.get("/health")
 async def health():
-    return {"status": "ok", "device": model_state.get("device", PROVIDER), "model": MODEL_ID}
+    return {"status": "ok", "device": model_state.get("device", PROVIDER), "model": MODEL_ID,
+            "formatting": formatting.ready()}
 
 
 if __name__ == "__main__":
```

Create `tests/test_api.py`:

```python
"""End to end, with the real speech model (skipped until it is downloaded)."""
import pytest

import paths

WAV = paths.MODEL_DIR / "test_wavs" / "0.wav"
if not WAV.is_file():
    pytest.skip("run src/download_model.py first", allow_module_level=True)

from fastapi.testclient import TestClient

import main


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def post(client, query=""):
    response = client.post(f"/transcribe{query}", files={"file": WAV.read_bytes()})
    assert response.status_code == 200
    return response.json()


def test_default_response_is_unchanged(client):
    assert list(post(client)) == ["text"]


def test_format_only_adds_a_field(client):
    plain, both = post(client), post(client, "?format=true")
    assert set(both) == {"text", "formatted"}
    assert both["text"] == plain["text"]
    assert both["formatted"] != plain["text"] and both["formatted"][0].isupper()


def test_words_and_format_together(client):
    assert set(post(client, "?words=true&format=true")) == {"text", "words", "formatted"}


def test_health_reports_formatting(client):
    assert client.get("/health").json()["formatting"] is True
```

Then run `uv run pytest`. Expected: all pass, none skipped. `test_api.py` loads the real speech
model, so it takes a few seconds.

## Step 5: docs and offline bundle

```diff
--- a/README.md
+++ b/README.md
@@ -37,14 +37,20 @@
 - `POST /transcribe` takes a multipart file upload (`file`) and returns `{"text": "..."}`.
   It accepts any format ffmpeg decodes (WAV, MP3, browser WebM/Opus, M4A, …).
   `?words=true` adds `"words": [{"word", "start", "end"}]` (seconds, approximate).
+  `?format=true` adds `"formatted"`: the same words with digits, punctuation and capitals
+  ("Cô sẽ cho 50 tỷ."). It can't fix misheard words, and `text` stays as it is.
 - `WS /ws/stream` gives a live preview. Send raw PCM16LE mono 16kHz binary frames. You
   receive `{"text": "..."}` messages, each holding the whole preview so far, about once a
   second. Close the socket when done, then POST the recording to `/transcribe` for the
   final text.
-- `GET /health` returns `{"status": "ok", "device": "cpu" | "cuda", "model": "..."}`.
+- `GET /health` returns `{"status": "ok", "device": "cpu" | "cuda", "model": "...", "formatting": true}`.
+  `formatting` is false when the punctuation model could not be loaded.
 
-Silence or noise returns `""` (a Silero VAD gate filters it out). The output has no
-punctuation and is lowercased by default (`TEXT_CASE`).
+Silence or noise returns `""` (a Silero VAD gate filters it out). `text` has no
+punctuation and is lowercased by default (`TEXT_CASE`); `formatted` is the readable version.
+
+Formatting uses [CunCAPU](https://huggingface.co/cun-research/CunCAPU) (weights
+CC BY-SA 4.0, derived from dragonSwing/vibert-capu), downloaded to `models/punctuation/`.
 
 ## Test pages
 
```

```diff
--- a/static/api.html
+++ b/static/api.html
@@ -48,6 +48,8 @@
 <p>Add <code>?words=true</code> to also get each word with its start and end time in seconds:
 <code>{"text": "...", "words": [{"word": "tìm", "start": 0.52, "end": 0.8}, ...]}</code>.
 Times are approximate: the model marks roughly where a word starts, and a word ends where the next one starts.</p>
+<p>Add <code>?format=true</code> to also get readable text with digits, punctuation and capitals:
+<code>{"text": "cô sẽ cho năm chục tỷ", "formatted": "Cô sẽ cho 50 tỷ."}</code>.</p>
 
 <h3>Example: browser (JavaScript)</h3>
 <p>The essentials only. This page's own source (view source) is the full version, with auto-stop on silence and error handling.
```

```diff
--- a/packaging/make-offline-bundle.ps1
+++ b/packaging/make-offline-bundle.ps1
@@ -32,7 +32,7 @@
 
 # 1. Make sure .venv matches uv.lock, and the model is downloaded.
 Invoke-Checked uv @("sync", "--frozen")
-if (-not (Test-Path "models\encoder.int8.onnx") -or -not (Test-Path "models\silero_vad.onnx")) {
+if (-not (Test-Path "models\encoder.int8.onnx") -or -not (Test-Path "models\silero_vad.onnx") -or -not (Test-Path "models\punctuation\MODEL_LICENSE.md")) {
     Invoke-Checked uv @("run", "--frozen", "src/download_model.py")
 }
 
@@ -65,7 +65,7 @@
 
 # 6. Smoke test: every package imports from the bundle's Python alone (-I ignores the
 #    environment and user site-packages).
-Invoke-Checked $py @("-I", "-c", "import sherpa_onnx, fastapi, uvicorn, multipart, numpy, imageio_ffmpeg, cryptography, dotenv, websockets, httptools; print('imports OK')")
+Invoke-Checked $py @("-I", "-c", "import sherpa_onnx, onnxruntime, fastapi, uvicorn, multipart, numpy, imageio_ffmpeg, cryptography, dotenv, websockets, httptools; print('imports OK')")
 Invoke-Checked $py @("-I", "-c", "import imageio_ffmpeg, os; p = imageio_ffmpeg.get_ffmpeg_exe(); assert os.path.isfile(p), p; print('ffmpeg OK')")
 
 # 7. Zip it (bsdtar ships with Windows 10+ and handles large files better than Compress-Archive).
```

The bundle already copies all of `models/`, so the model and its license go along with it.
In `text-formatting-plan.md`, change the status line to say this is built.

## Step 6: check it by hand

Start the server and send it a real recording:

```bash
uv run src/main.py
curl http://localhost:8123/health
curl "http://localhost:8123/transcribe?format=true" -F "file=@recording.mp3"
```

- `/health` shows `"formatting": true`.
- `formatted` has the same words as `text`, plus digits, punctuation and capitals.
- Rename `models/punctuation/cun-capu.onnx` and set `HTTPS_PROXY=http://127.0.0.1:9` to block the
  download. The server must still start, `/health` must show `"formatting": false`, and
  `formatted` must equal `text`. Undo both afterwards.

Still untested, so check before a release:

- **The offline bundle:** run `packaging\make-offline-bundle.ps1`. It needs internet and
  recreates `dist\phostt-server-offline`, so ask the owner first.
- **Linux:** run `uv sync` and `uv run pytest` there. The likely risk is `onnxruntime` clashing with the
  private copy inside sherpa-onnx; on Windows they run together fine.

## Done when

- [ ] `uv run pytest` passes with nothing skipped.
- [ ] A request without `format` returns exactly what it did before.
- [ ] The manual checks in step 6 pass, including the one without the model.
- [ ] README and the API page describe `?format=true`.

## Expected quality

Measured with this code on this server's output. "Errors as written" is word error rate on the
raw strings, split on spaces, so case, punctuation and digit style all count.

| Test clips | Before | After |
|-|-|-|
| FLEURS, 80 read sentences | 24.2% | 13.4% |
| LSVSC, 511 clips, mostly news | 21.3% | 16.5% |

It takes about 2 ms per short clip and 0.15 s for 1,300 words (about 5 minutes of speech).

To repeat the FLEURS check on the original machine, the clips and `references.tsv` are in
`D:\viet-asr-main\quality-test\samples\fleurs`.

## Known limits (don't try to fix these here)

- Misheard words stay wrong.
- The model sees only words, so some full stops land in the wrong place and some question marks
  are missing.
- Numbers read digit by digit in groups stay partly as words: "hai hai mốt" (221) becomes
  "hai 21".
- Unclear phrases such as "một triệu hai" (1,2 million) stay as words on purpose.

## Not in this build

- Formatting the live preview.
- Formatting individual `words`.
- Using pauses to place full stops (added later; see section 5 of the plan).
