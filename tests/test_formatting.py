import re

import numpy as np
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
def test_fillers_are_not_capitalized(loaded):
    text = "vì như vậy á mình bắt buộc phải chuyển nó về văn hóa việt nam nên á thỉnh thoảng á mình chấp nhận"
    assert "Á" not in formatting.format_text(text)
    assert "châu Á" in formatting.format_text("việt nam là một nước ở châu á").replace("Châu", "châu")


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


def test_silence_after():
    speech, silence = np.full(16000, 0.3, np.float32), np.zeros(8000, np.float32)
    audio = np.concatenate([speech, silence, speech])
    words = [{"word": "a", "start": 0.0}, {"word": "b", "start": 0.6}, {"word": "c", "start": 1.5}]
    assert formatting.silence_after(words, audio, 16000) == [0.0, 0.5, 0.0]
    assert formatting.silence_after([], audio, 16000) == []


def test_pauses_follow_merged_words():
    spoken = "cho năm chục tỷ sau khi".split()
    assert formatting._carry_over([0, 0, 0, 0.7, 0, 0], spoken, "cho 50 tỷ sau khi".split()) == [0, 0, 0.7, 0, 0]


@needs_model
def test_a_pause_ends_the_sentence(loaded):
    text = "chị không có cảm giác gì hết từ rất lâu rồi chị cứ nghĩ chị là một người đạo diễn"
    pauses = [0.0] * 18
    pauses[6] = 0.7
    assert "hết. Từ" not in formatting._punctuator.restore(text)
    assert "hết. Từ" in formatting._punctuator.restore(text, pauses)


def test_missing_model_returns_plain_text(tmp_path):
    assert not formatting.load(tmp_path)
    assert formatting.format_text("năm chục tỷ") == "năm chục tỷ"


def test_failure_returns_plain_text(monkeypatch):
    class Broken:
        def restore(self, text, pauses=None):
            raise RuntimeError("boom")

    monkeypatch.setattr(formatting, "_punctuator", Broken())
    assert formatting.format_text("xin chào") == "xin chào"
