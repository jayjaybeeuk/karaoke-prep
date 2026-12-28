import os
import queue
import sys
import threading
import time
from pathlib import Path

import pytest
from watchdog.events import (
    DirCreatedEvent,
    FileAttribEvent,
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileOpenedEvent,
)

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

import watcher  # noqa: E402
from library import Progress  # noqa: E402


@pytest.mark.parametrize(
    "event, expected",
    [
        (FileCreatedEvent("/in/song.MP3"), "/in/song.MP3"),
        (FileMovedEvent("/in/song.mp3.crdownload", "/in/song.mp3"), "/in/song.mp3"),
        # On macOS these can be the only events for a new file
        (FileAttribEvent("/in/song.mp3"), "/in/song.mp3"),
        (FileModifiedEvent("/in/song.mp3"), "/in/song.mp3"),
        (FileOpenedEvent("/in/song.mp3"), None),
        (FileDeletedEvent("/in/song.mp3"), None),
        (FileCreatedEvent("/in/song.lrc"), None),
        (FileCreatedEvent("/in/._song.mp3"), None),
        (DirCreatedEvent("/in/album.mp3"), None),
    ],
)
def test_handler_queues_mp3s(event, expected):
    songs = queue.Queue()
    watcher.MP3Handler(songs).dispatch(event)
    assert [str(p) for p in songs.queue] == ([str(Path(expected))] if expected else [])


def test_waits_for_copy_to_finish(tmp_path):
    song = tmp_path / "song.mp3"
    song.touch()

    def copy():
        with song.open("ab", buffering=0) as f:
            for _ in range(10):
                f.write(b"x" * 100)
                time.sleep(0.05)

    copier = threading.Thread(target=copy)
    copier.start()
    watcher.wait_until_settled(song, settle_seconds=0.3)
    size = song.stat().st_size
    copier.join()
    assert size == 1000


def test_one_bad_song_does_not_stop_the_queue(tmp_path, monkeypatch):
    processed = []

    def process(path):
        if path.name == "bad.mp3":
            raise ValueError("boom")
        processed.append(path.name)

    monkeypatch.setattr(watcher, "process_song", process)
    monkeypatch.setattr(watcher, "wait_until_settled", lambda path: path.stat())
    songs = queue.Queue()
    for name in ("bad.mp3", "missing.mp3", "good.mp3"):
        if name != "missing.mp3":
            (tmp_path / name).touch()
        songs.put(tmp_path / name)

    threading.Thread(target=watcher.process_queue, args=(songs, Progress()), daemon=True).start()
    songs.join()
    assert processed == ["good.mp3"]


def test_repeat_events_do_not_reprocess_a_song_unless_it_changed(tmp_path, monkeypatch):
    processed = []

    def fail(path):
        processed.append(path.read_text())
        raise ValueError("boom")

    monkeypatch.setattr(watcher, "process_song", fail)
    monkeypatch.setattr(watcher, "wait_until_settled", lambda path: None)
    song = tmp_path / "song.mp3"
    songs = queue.Queue()
    threading.Thread(target=watcher.process_queue, args=(songs, Progress()), daemon=True).start()

    for content in ("first", "second one"):
        song.write_text(content)
        for _ in range(3):
            songs.put(song)
        songs.join()
    assert processed == ["first", "second one"]


def test_failures_are_reported_and_can_be_retried(tmp_path, monkeypatch):
    seen = []
    progress = Progress()

    def process(path):
        seen.append(progress.current)
        if len(seen) == 1:
            raise ValueError("boom")

    monkeypatch.setattr(watcher, "process_song", process)
    monkeypatch.setattr(watcher, "wait_until_settled", lambda path: None)
    song = tmp_path / "song.mp3"
    song.touch()
    songs = queue.Queue()
    threading.Thread(target=watcher.process_queue, args=(songs, progress), daemon=True).start()

    songs.put(song)
    songs.join()
    assert list(progress.failed) == ["song.mp3"]
    assert progress.current is None

    progress.forget("song.mp3")
    songs.put(song)
    songs.join()
    assert seen == ["song.mp3", "song.mp3"]
    assert progress.failed == {}


def test_no_song_is_started_while_shutting_down(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, "process_song", lambda path: pytest.fail("started a song"))
    song = tmp_path / "song.mp3"
    song.touch()
    songs = queue.Queue()
    songs.put(song)
    watcher.process_queue(songs, Progress(stopping=True))  # Returns, rather than waiting
