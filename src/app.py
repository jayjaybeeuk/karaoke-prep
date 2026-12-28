"""Desktop app: Karaoke Prep and its web interface in a window of their own."""

import html
import importlib
import logging
import multiprocessing
import os
import socket
import sys
from pathlib import Path

logger = logging.getLogger("app")

APP_NAME = "Karaoke Prep"
# Fixed where possible, so the window keeps its queue from one launch to the next
PORT = 8737


def home_dir() -> Path:
    """Where the app keeps songs, videos and its log."""
    return Path(os.environ.get("KARAOKE_HOME") or Path.home() / "Music" / APP_NAME)


def set_up_environment(home: Path):
    """Set the defaults. This has to happen before the pipeline is imported."""
    for variable, folder in (
        ("INCOMING_DIR", "incoming"),
        ("MEDIA_DIR", "media"),
        ("CACHE_DIR", "cache"),
    ):
        os.environ.setdefault(variable, str(home / folder))
    # The bundled FFmpeg comes first: apps opened from the desktop have a very short PATH
    bundle = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    os.environ["PATH"] = os.pathsep.join([str(bundle / "bin"), os.environ.get("PATH", "")])


def log_to_file(path: Path):
    """A windowed app has no console, so send everything, child processes included, to a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    log = path.open("a", encoding="utf-8", errors="replace", buffering=1)
    for descriptor in (1, 2):
        os.dup2(log.fileno(), descriptor)
    sys.stdout = sys.stderr = log


def take_lock(path: Path):
    """Return an open, locked file, or None if another copy of the app holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.open("a")
    try:
        if sys.platform == "win32":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


def free_port(preferred: int) -> int:
    try:
        socket.create_server(("127.0.0.1", preferred)).close()
    except OSError:
        return 0  # Any free port
    return preferred


def stop_child_processes():
    """Stop any vocal removal or rendering still running, so it doesn't outlive the app."""
    import psutil

    for child in psutil.Process().children(recursive=True):
        try:
            child.kill()
        except psutil.NoSuchProcess:
            pass


def open_interface(window, url: str):
    """Show the interface, with full screen video on: the Mac web view leaves it switched off."""
    window.events.loaded.wait()
    if sys.platform == "darwin":
        from PyObjCTools import AppHelper

        def allow_full_screen():
            preferences = window.native.contentView().configuration().preferences()
            preferences.setElementFullscreenEnabled_(True)

        AppHelper.callAfter(allow_full_screen)  # Must run on the main thread
    # The setting only applies to pages loaded after it, hence the blank page to begin with
    window.load_url(url)


def show_message(message: str):
    import webview

    text = html.escape(message)
    webview.create_window(
        APP_NAME,
        html=f"<body style='font:16px system-ui;padding:24px;white-space:pre-wrap'>{text}</body>",
        width=560,
        height=280,
    )
    webview.start()


def run_window(home: Path):
    import webview

    lock = take_lock(home / ".lock")
    if not lock:
        show_message(f"{APP_NAME} is already open.")
        return
    try:
        os.environ.setdefault("WEB_PORT", str(free_port(PORT)))
        import watcher

        server, stop = watcher.start()
    except (Exception, SystemExit) as e:
        logger.exception("Could not start")
        show_message(f"{APP_NAME} couldn't start.\n\n{e}\n\nDetails: {home / 'app.log'}")
        return

    window = webview.create_window(
        APP_NAME,
        html="<body style='background:#111b63'></body>",
        width=1280,
        height=860,
        min_size=(400, 560),
    )

    def shut_down():
        stop()  # First, so that no new song is started
        stop_child_processes()

    # On macOS, quitting from the menu ends the process without returning from start()
    window.events.closing += shut_down
    webview.start(
        open_interface,
        (window, f"http://127.0.0.1:{server.port}"),
        private_mode=False,
        storage_path=str(home / "window"),
    )
    shut_down()


def self_test(mp3: Path) -> int:
    """Check that a build has everything it needs, by making a video from one song."""
    from urllib.request import urlopen

    # Set before the watcher is imported, which is when it reads the port
    os.environ.setdefault("WEB_PORT", "0")
    import pipeline
    import watcher

    importlib.import_module(
        f"webview.platforms.{'winforms' if sys.platform == 'win32' else 'cocoa'}"
    )
    server, stop = watcher.start()
    try:
        for path in ("", "/app.js", "/api/songs"):
            urlopen(f"http://127.0.0.1:{server.port}{path}", timeout=10).close()
        video = pipeline.process_song(mp3)
    finally:
        stop()
    logger.info("Self-test passed: %s", video)
    return 0


def main():
    multiprocessing.freeze_support()
    arguments = sys.argv[1:]
    home = home_dir()
    if getattr(sys, "frozen", False):
        log_to_file(home / "app.log")

    if arguments[:1] == ["--demucs"]:
        # The packaged app has no "python -m demucs", so it runs itself again instead
        from demucs.separate import main as demucs

        demucs(arguments[1:])
        return

    set_up_environment(home)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    if arguments[:1] == ["--self-test"]:
        # Watch an empty folder, so the watcher doesn't work on the same song at the same time
        sys.exit(self_test(Path(arguments[1]).resolve()))
    run_window(home)


if __name__ == "__main__":
    main()
