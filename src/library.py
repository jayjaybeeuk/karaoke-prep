"""Work out which songs exist and what state each one is in."""

import logging
import subprocess
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from lyrics import LyricsUnavailableError
from metadata import extract_metadata
from pipeline import safe_song_name

logger = logging.getLogger(__name__)


class Status(StrEnum):
    READY = "ready"
    PROCESSING = "processing"
    QUEUED = "queued"
    FAILED = "failed"


@dataclass
class Progress:
    """What the worker thread is doing. Keyed by file name, as /incoming isn't recursive."""

    current: str | None = None
    failed: dict[str, str] = field(default_factory=dict)
    # The version of each file that was last processed, so repeat events can be ignored
    handled: dict[str, tuple[int, int]] = field(default_factory=dict)
    # Set when shutting down, so that no new song is started
    stopping: bool = False

    def status_of(self, filename: str) -> Status:
        if filename == self.current:
            return Status.PROCESSING
        return Status.FAILED if filename in self.failed else Status.QUEUED

    def forget(self, filename: str):
        """Let a file that has already been handled be processed again."""
        self.failed.pop(filename, None)
        self.handled.pop(filename, None)


@dataclass
class Song:
    name: str
    title: str
    artist: str | None
    status: Status
    error: str | None = None
    has_lyrics: bool | None = None  # None if we can't tell
    source: Path | None = None
    video: Path | None = None

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "artist": self.artist,
            "status": self.status,
            "error": self.error,
            "hasLyrics": self.has_lyrics,
        }


def file_version(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def describe_error(error: Exception) -> str:
    """Explain a failure to someone who can't see the log."""
    if isinstance(error, LyricsUnavailableError):
        return "Couldn't reach LRCLIB to look up the lyrics. Check your internet connection."
    if isinstance(error, subprocess.CalledProcessError):
        if error.cmd[0] == "ffmpeg":
            return "FFmpeg couldn't make the video. The log has the details."
        return "The vocals couldn't be removed. The MP3 may be damaged."
    return "Something went wrong. The log has the details."


class Library:
    def __init__(self, incoming_dir: Path, media_dir: Path, cache_dir: Path, progress: Progress):
        self.incoming_dir = incoming_dir
        self.media_dir = media_dir
        self.cache_dir = cache_dir
        self.progress = progress
        # The page polls, so don't read every file's tags each time
        self._tags: dict[Path, tuple[tuple[int, int], dict]] = {}

    def songs(self) -> list[Song]:
        # Everything in the media folder can be sung, even if its MP3 has since been removed
        found = {path.stem: self._from_video(path) for path in _files(self.media_dir, ".mp4")}

        for path in _files(self.incoming_dir, ".mp3"):
            try:
                meta = self._read_tags(path)
            except FileNotFoundError:
                continue
            artist = None if meta["artist"] == "Unknown" else meta["artist"]
            name = safe_song_name(meta["artist"], meta["title"])
            song = found.get(name)
            if song and song.video:
                # Tags keep the punctuation that file names lose
                song.title, song.artist, song.source = meta["title"], artist, path
                continue
            status = self.progress.status_of(path.name)
            # Two MP3s can be the same song. Report the one that is still going to be made.
            if song and song.status != Status.FAILED:
                continue
            found[name] = Song(
                name=name,
                title=meta["title"],
                artist=artist,
                status=status,
                error=self.progress.failed.get(path.name),
                source=path,
            )
        return sorted(
            found.values(), key=lambda s: ((s.artist or "").casefold(), s.title.casefold())
        )

    def find(self, name: str) -> Song | None:
        # Matching against what is on disk, rather than building a path from the name, means a
        # request can't reach any other file.
        return next((song for song in self.songs() if song.name == name), None)

    def _from_video(self, path: Path) -> Song:
        artist, separator, title = path.stem.partition(" - ")
        if not separator:
            artist, title = "", path.stem
        return Song(
            name=path.stem,
            title=title,
            artist=None if artist in ("", "Unknown") else artist,
            status=Status.READY,
            has_lyrics=self._has_lyrics(path.stem),
            video=path,
        )

    def _has_lyrics(self, name: str) -> bool | None:
        song_cache = self.cache_dir / name
        if not song_cache.is_dir():
            return None
        try:
            return (song_cache / "lyrics.lrc").stat().st_size > 0
        except FileNotFoundError:
            return False

    def _read_tags(self, path: Path) -> dict:
        version = file_version(path)
        cached = self._tags.get(path)
        if cached and cached[0] == version:
            return cached[1]
        meta = extract_metadata(path)
        self._tags[path] = (version, meta)
        return meta


def _files(directory: Path, suffix: str) -> list[Path]:
    if not directory.is_dir():
        return []
    # Hidden files are partial output, or the companions macOS writes to network shares
    return sorted(
        path
        for path in directory.iterdir()
        if path.suffix.lower() == suffix and not path.name.startswith(".") and path.is_file()
    )
