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


# The model writes "tivi" in this clip; boosting "ti vi" changes it.
TV_WAV = WAV.with_name("2.wav")


def post_tv(client, words=None, query=""):
    response = client.post(f"/transcribe{query}", files={"file": TV_WAV.read_bytes()},
                           data=None if words is None else {"hotwords": words})
    assert response.status_code == 200
    return response.json()


def test_request_hotwords_apply_to_that_request_only(client):
    assert post_tv(client) == {"text": "âm lượng tivi giảm"}
    assert post_tv(client, "Phú Mỹ Hưng, ti vi") == {"text": "âm lượng ti vi giảm"}
    assert post_tv(client) == {"text": "âm lượng tivi giảm"}


def test_request_hotwords_keep_their_casing(client):
    result = post_tv(client, "TiVi", "?format=true")
    assert "TiVi" in result["text"] and "TiVi" in result["formatted"]


def test_unusable_request_hotwords_are_reported(client):
    result = post_tv(client, "Quận 7, ti vi\nA/B :9")
    assert result == {"text": "âm lượng ti vi giảm", "skipped_hotwords": ["Quận 7", "A/B :9"]}


def test_without_beam_search_hotwords_never_reach_sherpa(client, monkeypatch):
    # In greedy mode they would kill the server process.
    monkeypatch.setattr(main, "CAN_BOOST", False)
    assert post_tv(client, "ti vi") == {"text": "âm lượng tivi giảm"}


def preview(client, *messages):
    pcm = (main.load_audio(TV_WAV.read_bytes()) * 32767).astype("int16").tobytes()
    with client.websocket_connect("/ws/stream") as ws:
        for message in messages:
            ws.send_text(message)
        ws.send_bytes(pcm)
        return ws.receive_json()


def test_stream_hotwords(client):
    assert preview(client) == {"text": "âm lượng tivi giảm"}
    assert preview(client, '{"hotwords": ["Zalo", "ti vi"]}') == {"text": "âm lượng ti vi giảm"}
    assert preview(client, '{"hotwords": "ti vi"}') == {"text": "âm lượng ti vi giảm"}
    # A new list replaces the old one.
    assert preview(client, '{"hotwords": ["ti vi"]}', '{"hotwords": []}') == {"text": "âm lượng tivi giảm"}


@pytest.mark.parametrize("bad", ["hello", "[1]", "{}", '{"hotwords": 5}', '{"hotwords": [1]}', '{"hotwords": null}'])
def test_bad_stream_message_is_ignored(client, bad):
    assert preview(client, '{"hotwords": ["ti vi"]}', bad) == {"text": "âm lượng ti vi giảm"}
