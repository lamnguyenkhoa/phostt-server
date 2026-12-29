import unicodedata

from hotwords import MAX_REQUEST_WORDS, RequestHotwords


def test_splits_cleans_and_drops_duplicates():
    words = RequestHotwords(" Phú  Mỹ Hưng, zalo\nZalo,,\r\n")
    assert words.sherpa == "PHÚ MỸ HƯNG/ZALO"
    assert words.skipped == []


def test_accents_typed_as_separate_characters_work():
    assert RequestHotwords(unicodedata.normalize("NFD", "Tràng Tiền")).sherpa == "TRÀNG TIỀN"


def test_empty():
    words = RequestHotwords("")
    assert words.sherpa is None and words.fix_casing("a b") == "a b"


def test_limits():
    letters = "abcdefghijklmnopqrstuvwxyz"
    many = [a + b for a in letters for b in letters][:MAX_REQUEST_WORDS + 5]
    words = RequestHotwords(",".join(many))
    assert words.sherpa.count("/") == MAX_REQUEST_WORDS - 1
    assert words.skipped == many[-5:]
    assert RequestHotwords("a" * 101).skipped == ["a" * 101]


def test_sherpa_separators_cannot_be_injected():
    words = RequestHotwords("zalo/live, zalo :9.0")
    assert words.sherpa is None and len(words.skipped) == 2
