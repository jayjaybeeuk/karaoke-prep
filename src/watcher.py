"""Watch incoming directory for new MP3s and process them."""

import logging
import os
import queue
import signal
import threading
import time
from pathlib import Path

from watchdog.events import (
    EVENT_TYPE_CLOSED_NO_WRITE,
    EVENT_TYPE_DELETED,
    EVENT_TYPE_OPENED,
    FileSystemEventHandler,
)
from watchdog.observers import Observer

from pipeline import check_environment, process_song

logger = logging.getLogger(__name__)

INCOMING_DIR = os.environ.get("INCOMING_DIR", "/incoming")

# Events that can't mean a song has arrived or changed
IGNORED_EVENTS = (EVENT_TYPE_DELETED, EVENT_TYPE_OPENED, EVENT_TYPE_CLOSED_NO_WRITE)

# A file is considered fully copied once it hasn't changed for this long.
SETTLE_SECONDS = 3.0


class MP3Handler(FileSystemEventHandler):
    """Queues new MP3s, so slow processing never holds up event delivery."""

    def __init__(self, songs: queue.Queue):
        self.songs = songs

    def on_any_event(self, event):
        # Don't rely on "created" events. macOS adds an attribute to files in protected folders
        # such as Documents, and when that is reported first, watchdog drops the "created" event.
        # process_queue ignores the repeats this causes.
        if not event.is_directory and event.event_type not in IGNORED_EVENTS:
            # Browsers and sync tools download to a temp name, then rename
            self.enqueue(event.dest_path or event.src_path)

    def enqueue(self, path):
        path = Path(os.fsdecode(path))
        # Skip hidden files, such as the "._song.mp3" companions macOS writes to network shares
        if path.suffix.lower() == ".mp3" and not path.name.startswith("."):
            self.songs.put(path)


def file_version(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def wait_until_settled(path: Path, settle_seconds: float = SETTLE_SECONDS):
    """Block until the file stops changing, so a half-copied MP3 is never processed."""
    previous = None
    while True:
        stat = path.stat()
        # ctime as well, because some copy tools set an old mtime before they finish
        if time.time() - max(stat.st_mtime, stat.st_ctime) > settle_seconds:
            return
        current = file_version(path)
        if current == previous:
            return
        previous = current
        time.sleep(settle_seconds)


def process_queue(songs: queue.Queue):
    """Process queued songs one at a time, forever."""
    handled: dict[Path, tuple[int, int]] = {}
    while True:
        path = songs.get()
        try:
            if handled.get(path) == file_version(path):
                continue
            logger.info("New file detected: %s", path)
            wait_until_settled(path)
            handled[path] = file_version(path)
            process_song(path)
        except FileNotFoundError as e:
            if path.exists():
                logger.exception("Error processing %s", path)
            else:
                logger.warning("Skipping %s: %s", path, e.strerror)
        except Exception:
            logger.exception("Error processing %s", path)
        finally:
            songs.task_done()


def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    try:
        check_environment()
    except RuntimeError as e:
        raise SystemExit(f"Cannot start: {e}") from e

    incoming = Path(INCOMING_DIR)
    incoming.mkdir(parents=True, exist_ok=True)

    # `docker stop` sends SIGTERM, which Python ignores by default when running as PID 1
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    songs = queue.Queue()
    handler = MP3Handler(songs)
    observer = Observer()
    observer.schedule(handler, INCOMING_DIR, recursive=False)
    observer.start()
    logger.info("Watching %s for new MP3s...", INCOMING_DIR)

    # Pick up anything that arrived, or failed, while we weren't running. Songs that are
    # already done are skipped by process_song.
    for path in sorted(incoming.iterdir()):
        if path.is_file():
            handler.enqueue(path)

    # Daemon, so shutdown doesn't wait for a song in progress. Outputs are only moved into
    # place once complete, so abandoning one is safe.
    threading.Thread(target=process_queue, args=(songs,), daemon=True).start()

    # Wait in short steps: on Windows, Ctrl+C can't interrupt a wait that has no timeout
    while not stop.wait(1):
        pass
    logger.info("Shutting down")
    observer.stop()
    observer.join()


if __name__ == "__main__":
    main()
