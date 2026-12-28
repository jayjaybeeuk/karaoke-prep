import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from mutagen.easyid3 import EasyID3

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

import web  # noqa: E402
from library import Library, Progress, describe_error  # noqa: E402
from lyrics import LyricsUnavailableError  # noqa: E402


@pytest.fixture
def app(tmp_path):
    """The web interface, running on a real port."""
    dirs = [tmp_path / name for name in ("incoming", "media", "cache")]
    for directory in dirs:
        directory.mkdir()
    progress = Progress()
    queued = []
    server = web.WebServer(web.create_app(Library(*dirs, progress), queued.append), "127.0.0.1", 0)
    server.start()
    yield SimpleNamespace(
        url=f"http://127.0.0.1:{server.port}",
        incoming=dirs[0],
        media=dirs[1],
        cache=dirs[2],
        progress=progress,
        queued=queued,
        server=server,
    )
    server.stop()


def add_mp3(app, filename, artist=None, title=None) -> Path:
    path = app.incoming / filename
    path.write_bytes(b"\xff\xfb\x90\x00" * 100)
    if title:
        tags = EasyID3()
        tags["artist"], tags["title"] = artist, title
        tags.save(path)
    return path


def get_songs(app) -> list[dict]:
    response = requests.get(f"{app.url}/api/songs", timeout=5)
    assert response.status_code == 200
    return response.json()["songs"]


def upload(app, filename, data=b"data", **kwargs):
    # Percent-encode everything, as the page does
    quoted = requests.utils.quote(filename, safe="")
    return requests.put(f"{app.url}/api/uploads/{quoted}", data=data, timeout=5, **kwargs)


def test_page_and_assets_are_served(app):
    assert "Karaoke Prep" in requests.get(app.url, timeout=5).text
    for asset in ("app.js", "style.css", "icon.svg"):
        assert requests.get(f"{app.url}/{asset}", timeout=5).status_code == 200


def test_song_goes_through_every_status(app):
    add_mp3(app, "track.mp3", "AC/DC", "T.N.T.")
    song = {
        "name": "ACDC - TNT",
        "title": "T.N.T.",
        "artist": "AC/DC",
        "status": "queued",
        "error": None,
        "hasLyrics": None,
    }
    assert get_songs(app) == [song]

    app.progress.current = "track.mp3"
    assert get_songs(app) == [song | {"status": "processing"}]

    app.progress.current = None
    app.progress.failed["track.mp3"] = "It broke"
    assert get_songs(app) == [song | {"status": "failed", "error": "It broke"}]

    # The video wins over an earlier failure, and the title keeps its punctuation
    (app.media / "ACDC - TNT.mp4").touch()
    assert get_songs(app) == [song | {"status": "ready"}]


def test_videos_without_an_mp3_are_listed(app):
    (app.media / "Beyoncé - Halo.mp4").touch()
    (app.media / "Unknown - demo.mp4").touch()
    (app.media / "holiday.mp4").touch()
    (app.media / ".partial-Beyoncé - Halo.mp4").touch()
    (app.media / "notes.txt").touch()
    assert [(s["artist"], s["title"]) for s in get_songs(app)] == [
        (None, "demo"),
        (None, "holiday"),
        ("Beyoncé", "Halo"),
    ]


def test_missing_lyrics_are_reported(app):
    for name in ("A - with", "B - without"):
        (app.media / f"{name}.mp4").touch()
        (app.cache / name).mkdir()
    (app.cache / "A - with" / "lyrics.lrc").write_text("[00:01.00]Hello")
    assert [s["hasLyrics"] for s in get_songs(app)] == [True, False]


def test_one_entry_for_two_copies_of_a_song(app):
    add_mp3(app, "a.mp3", "Artist", "Song")
    add_mp3(app, "b.mp3", "Artist", "Song")
    app.progress.failed["a.mp3"] = "It broke"
    assert [s["status"] for s in get_songs(app)] == ["queued"]


def test_video_supports_seeking(app):
    (app.media / "Beyoncé - Halo.mp4").write_bytes(b"0123456789")
    url = f"{app.url}/api/songs/{requests.utils.quote('Beyoncé - Halo')}/video"
    response = requests.get(url, headers={"Range": "bytes=2-4"}, timeout=5)
    assert (response.status_code, response.content) == (206, b"234")
    assert response.headers["Content-Type"] == "video/mp4"


@pytest.mark.parametrize("name", ["missing", "..%2Fsecret", "%2E%2E%2Fsecret", "..%5Csecret"])
def test_only_songs_in_the_library_can_be_played(app, name):
    (app.media.parent / "secret.mp4").write_bytes(b"secret")
    response = requests.get(f"{app.url}/api/songs/{name}/video", timeout=5)
    assert response.status_code == 404


def test_upload(app):
    assert upload(app, "米津玄師.lrc", b"[00:01.00]Hi").status_code == 201
    assert app.queued == []
    assert upload(app, "米津玄師.mp3", b"music").status_code == 201
    assert app.queued == [app.incoming / "米津玄師.mp3"]
    assert (app.incoming / "米津玄師.mp3").read_bytes() == b"music"
    assert sorted(p.suffix for p in app.incoming.iterdir()) == [".lrc", ".mp3"]


def test_upload_never_overwrites(app):
    song = add_mp3(app, "song.mp3")
    before = song.read_bytes()
    assert upload(app, "song.mp3", b"other").status_code == 409
    assert song.read_bytes() == before
    assert app.queued == []


@pytest.mark.parametrize(
    "filename, status",
    [
        ("song.exe", 415),
        ("song", 415),
        (".hidden.mp3", 400),
        ("..\\song.mp3", 400),
        ("C:song.mp3", 400),
        ("a" * 250 + ".mp3", 400),
        ("../song.mp3", 405),  # Not an upload address at all
    ],
)
def test_upload_rejects_bad_names(app, filename, status):
    assert upload(app, filename).status_code == status
    assert list(app.incoming.iterdir()) == []
    assert [p.name for p in app.incoming.parent.iterdir() if p.is_file()] == []


def test_upload_rejects_bad_sizes(app, monkeypatch):
    monkeypatch.setitem(web.MAX_UPLOAD_BYTES, ".mp3", 10)
    assert upload(app, "song.mp3", b"x" * 11).status_code == 413
    assert upload(app, "song.mp3", b"").status_code == 400
    assert list(app.incoming.iterdir()) == []


def test_other_websites_cannot_make_changes(app):
    evil = {"Origin": "https://evil.example"}
    assert upload(app, "song.mp3", headers=evil).status_code == 403
    assert list(app.incoming.iterdir()) == []
    assert upload(app, "song.mp3", headers={"Origin": app.url}).status_code == 201


def test_public_domain_pointed_here_is_refused(app):
    response = requests.get(f"{app.url}/api/songs", headers={"Host": "evil.example"}, timeout=5)
    assert response.status_code == 403


@pytest.mark.parametrize(
    "host, allowed",
    [
        ("127.0.0.1:8080", True),
        ("192.168.1.20:8080", True),
        ("[::1]:8080", True),
        ("localhost:8080", True),
        ("mac-mini:8080", True),
        ("mac-mini.local:8080", True),
        ("evil.example:8080", False),
        ("127.0.0.1.evil.example", False),
    ],
)
def test_is_local_name(host, allowed):
    assert web.is_local_name(host) is allowed


def test_retry(app):
    path = add_mp3(app, "song.mp3", "Artist", "Song")
    url = f"{app.url}/api/songs/Artist%20-%20Song/retry"
    assert requests.post(url, timeout=5).status_code == 409

    app.progress.failed["song.mp3"] = "It broke"
    app.progress.handled["song.mp3"] = (1, 1)
    assert requests.post(url, timeout=5).status_code == 202
    assert app.queued == [path]
    assert app.progress == Progress()


def test_port_already_in_use(app):
    with pytest.raises(OSError):
        web.WebServer(app.server.server.config.app, "127.0.0.1", app.server.port)


@pytest.mark.parametrize(
    "error, expected",
    [
        (LyricsUnavailableError("https://..."), "LRCLIB"),
        (subprocess.CalledProcessError(1, ["ffmpeg", "-y"]), "FFmpeg"),
        (subprocess.CalledProcessError(1, [sys.executable, "-m", "demucs"]), "vocals"),
        (ValueError("/private/path"), "Something went wrong"),
    ],
)
def test_errors_are_explained(error, expected):
    assert expected in describe_error(error)
