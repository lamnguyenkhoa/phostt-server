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


def test_missing_model_returns_plain_text(tmp_path):
    assert not formatting.load(tmp_path)
    assert formatting.format_text("năm chục tỷ") == "năm chục tỷ"


def test_failure_returns_plain_text(monkeypatch):
    class Broken:
        def restore(self, text):
            raise RuntimeError("boom")

    monkeypatch.setattr(formatting, "_punctuator", Broken())
    assert formatting.format_text("xin chào") == "xin chào"
