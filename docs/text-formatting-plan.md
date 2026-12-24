# Plan: punctuation, capitals and digits

Status: built (`?format=true`) on 2026-12-23. This file explains the
choice; the code and steps are in [text-formatting-build.md](text-formatting-build.md).
The numbers below come from an early prototype run on this server's real output. The
final code scores slightly better (13.4% and 16.5% errors as written).

Goal: turn

    cô hứa suông là cô sẽ cho năm chục tỷ sau khi điều tra ra tôi không cần lấy tiền của cô

into readable text ("… 50 tỷ …", with capitals and punctuation) without changing which
words were recognized.

**Decision: keep the current speech model and add a text step after it.** Digits come
from rules, then a small punctuation and capitals model (CunCAPU, 6 MB, about 2 ms per
clip).

## 1. How VietASR does it

[VietASR](https://github.com/dangvansam/viet-asr) has no formatting step. Its speech
model writes formatted text directly, because its output vocabulary contains it:

| | VietASR model | Our model (`zipformer-vi-int8-2025-04-20`) |
|-|-|-|
| Vocabulary | 8,192 tokens | 2,000 tokens |
| Case | upper and lower | uppercase only |
| Punctuation tokens | `.` `,` `?` `!` `:` `%` quotes and more | none |
| Digit tokens | `0`–`9`, `.000`, `.000.000`, `.000.000.000` | none |

The model hears "chín mươi sáu tỷ" and emits `96 tỷ`; the code only joins the tokens
together. For that it must have been trained on formatted transcripts (inferred from the
vocabulary; the training recipe isn't published in the repo).

Two parts of that repo look like formatting steps but don't do this work by default:
- `punctuation` module: a placeholder that always reports `applied: false`.
- `itn` module: real rule-based number conversion (grammars from FunASR), but off by
  default.

**We can't switch this on in our model.** It has no tokens for lowercase, punctuation or
digits. Getting the same behaviour means retraining it with a new vocabulary on
formatted transcripts.

## 2. Options

| Option | Verdict |
|-|-|
| **A. Text step after recognition** | **Chosen.** Keeps our word accuracy, cheap, can be turned off |
| B. Use VietASR's model instead | Rejected. It drops more words: 9.4–9.9% of words wrong against our 6.9% on news and stories, 16% against 6.5% on read sentences |
| C. Run both models and copy VietASR's formatting onto our words | Rejected. Formats worse than A and needs a second speech model |
| D. Retrain our model on formatted text | Later, if ever. Needs a GPU and a large formatted speech set |

### Measurements

Input: this server's output for public test clips. Capitals and punctuation are F1
scores (higher is better), counted on correctly recognized words. "Errors as written" is
WER where case, punctuation and digit style all count (lower is better).

FLEURS, 80 read sentences:

| | Capitals | Punctuation | Errors as written | Time per clip |
|-|-|-|-|-|
| This server today | 0 | 0 | 24.2% | – |
| VietASR | 47 | 61 | 27.7% | – |
| **Digits + CunCAPU** | 71 | 78 | 13.7% | 2.4 ms |
| Digits + ViBERT-capu | 80 | 83 | 12.4% | 137 ms |
| Digits + copy from VietASR (C) | 41 | 56 | 20.2% | second speech model |

LSVSC, 511 clips, mostly news:

| | Capitals | Punctuation | Errors as written | Time per clip |
|-|-|-|-|-|
| This server today | 0 | 0 | 21.3% | – |
| VietASR | 80 | 45 | 20.6% | – |
| **Digits + CunCAPU** | 83 | 46 | 16.9% | 2.3 ms |
| Digits + ViBERT-capu | 78 | 46 | 18.4% | 135 ms |
| Digits + copy from VietASR (C) | 73 | 43 | 18.8% | second speech model |

LSVSC transcripts are punctuated inconsistently, so its punctuation scores are only good
for comparing rows. On 111 three-sentence paragraphs with perfect words, the two models
were level (capitals 80 and 80, punctuation 65 and 63).

### Why CunCAPU

[CunCAPU](https://huggingface.co/cun-research/CunCAPU) is a small Vietnamese model
distilled from [ViBERT-capu](https://huggingface.co/dragonSwing/vibert-capu). Accuracy is
close, it is about 55 times faster, and it is 6 MB instead of 116 MB.

- **License:** the weights are CC-BY-SA-4.0. The offline bundle redistributes them, so
  it must include the attribution and license.
- **It is new** (published 2026-12-13). Pin the revision and checksum, and keep the
  model behind a small interface so ViBERT-capu can replace it.

The popular multilingual `xlm-roberta_punctuation_fullstop_truecase` doesn't list
Vietnamese among its languages.

## 3. Design

Digits by rule, then CunCAPU, on the whole joined transcript, so a sentence that crosses a
30 s cut is handled properly. It is opt-in (`?format=true`) and adds a `formatted` field;
`text` never changes. See [text-formatting-build.md](text-formatting-build.md).

## 4. Known limits

- **It can't fix recognition errors.** "ăn chậm" (should be "ăn chặn") stays wrong and
  looks more trustworthy once formatted.
- **The model works from words only,** so it can't hear a questioning tone (pauses: see section 5). On a real
  57 s clip it wrote "cho 50 tỷ. Sau khi điều tra ra tôi không cần…", with the full stop
  probably in the wrong place, and it missed the question mark after "đúng không".
- **A wrong digit is worse than a number in words.** Keep `text` available beside
  `formatted`, above all for the addresses and phone numbers in
  [dispatch-call-plan.md](dispatch-call-plan.md).

## 5. Update 2026-12-24: pauses, and scores on conversation

A silence of 0.2 s or more in the audio now makes a sentence end more likely. Measured
with `eval/score.py` on 50 hand-corrected conversational clips, ignoring each clip's last mark:

| | Errors as written | Sentence ends (F1) | Any mark (F1) |
|-|-|-|-|
| Tuning, 31 clips: without → with pauses | 9.2% → 8.9% | 39 → 54 | 58 → 63 |
| Held back, 19 clips: without → with pauses | 9.9% → 10.1% | 19 → 29 | 53 → 55 |

Sentence ends are still the weak spot: speakers often run sentences together without a
pause. Gaps between word times were a weaker signal than silence in the audio. The next
step would be fine-tuning the punctuation model on conversational text.
