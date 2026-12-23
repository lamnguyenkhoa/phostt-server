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
