import os
import sys
from unittest.mock import Mock

import pytest
import requests

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

import lyrics  # noqa: E402


def respond(monkeypatch, status, body=b"{}"):
    resp = requests.Response()
    resp.status_code = status
    resp._content = body
    monkeypatch.setattr(lyrics.session, "get", Mock(return_value=resp))


def test_returns_synced_lyrics(monkeypatch):
    respond(monkeypatch, 200, b'{"syncedLyrics": "[00:01.00]Hi", "plainLyrics": "Hi"}')
    assert lyrics.fetch_lyrics("A", "B") == "[00:01.00]Hi"


@pytest.mark.parametrize(
    "status, body",
    [(404, b"{}"), (200, b'{"syncedLyrics": null, "plainLyrics": "Hi"}')],
)
def test_returns_none_when_there_are_no_synced_lyrics(monkeypatch, status, body):
    respond(monkeypatch, status, body)
    assert lyrics.fetch_lyrics("A", "B") is None


@pytest.mark.parametrize("status, body", [(403, b""), (503, b""), (200, b"<html>login</html>")])
def test_raises_when_lrclib_gives_no_answer(monkeypatch, status, body):
    respond(monkeypatch, status, body)
    with pytest.raises(lyrics.LyricsUnavailableError):
        lyrics.fetch_lyrics("A", "B")


def test_raises_when_offline(monkeypatch):
    monkeypatch.setattr(lyrics.session, "get", Mock(side_effect=requests.ConnectionError("down")))
    with pytest.raises(lyrics.LyricsUnavailableError):
        lyrics.fetch_lyrics("A", "B")
