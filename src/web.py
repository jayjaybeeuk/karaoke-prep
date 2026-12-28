"""Web interface for choosing, adding and playing songs."""

import ipaddress
import logging
import os
import re
import socket
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from library import Library, Status
from pipeline import model_is_downloaded

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"

MEGABYTE = 1024 * 1024
MAX_UPLOAD_BYTES = {".mp3": 200 * MEGABYTE, ".lrc": 1 * MEGABYTE}
MAX_FILENAME_BYTES = 200
# Not allowed in file names on at least one of Windows, macOS and Linux
UNSAFE_FILENAME = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')


def is_local_name(host: str) -> bool:
    """Whether a Host header names this machine in a way a public website couldn't."""
    name = urlsplit(f"//{host}").hostname or ""
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        # A public domain always has a dot, and can't end in any of these
        return "." not in name or name.endswith((".local", ".lan", ".home.arpa", ".localhost"))


class SameOriginMiddleware:
    """Stop other websites open in the same browser from reaching the library."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            request = Request(scope)
            host = request.headers.get("host", "")
            origin = request.headers.get("origin")
            changes = scope["method"] not in ("GET", "HEAD")
            # The first check stops a public domain that has been pointed at this machine
            if not is_local_name(host) or (changes and origin and urlsplit(origin).netloc != host):
                response = _error("Requests from other websites aren't allowed.", 403)
                return await response(scope, receive, send)
        await self.app(scope, receive, send)


def _error(message: str, status_code: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status_code)


async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    return _error(exc.detail, exc.status_code)


def check_filename(filename: str) -> str:
    """Return the file's extension, or raise if it isn't a name we can store."""
    suffix = Path(filename).suffix.lower()
    if suffix not in MAX_UPLOAD_BYTES:
        raise HTTPException(415, "Only .mp3 and .lrc files can be added.")
    if filename.startswith(".") or UNSAFE_FILENAME.search(filename):
        raise HTTPException(400, "Rename the file without special characters, then try again.")
    if len(filename.encode("utf-8", "surrogatepass")) > MAX_FILENAME_BYTES:
        raise HTTPException(400, "Give the file a shorter name, then try again.")
    return suffix


def create_app(library: Library, enqueue: Callable[[Path], None]) -> Starlette:
    def list_songs(request: Request) -> JSONResponse:
        songs = [song.to_json() for song in library.songs()]
        return JSONResponse({"songs": songs, "modelReady": model_is_downloaded()})

    def play_video(request: Request) -> FileResponse:
        song = library.find(request.path_params["name"])
        if not song or not song.video:
            raise HTTPException(404, "That song isn't ready to play.")
        return FileResponse(song.video, media_type="video/mp4")

    def retry_song(request: Request) -> JSONResponse:
        song = library.find(request.path_params["name"])
        if not song or song.status != Status.FAILED:
            raise HTTPException(409, "That song doesn't need to be retried.")
        library.progress.forget(song.source.name)
        enqueue(song.source)
        return JSONResponse({}, status_code=202)

    async def upload(request: Request) -> JSONResponse:
        filename = request.path_params["filename"]
        suffix = check_filename(filename)
        destination = library.incoming_dir / filename
        already_there = HTTPException(409, "A file with this name has already been added.")
        if destination.exists():
            raise already_there

        # Hidden, so the watcher ignores it until it is complete
        fd, partial = tempfile.mkstemp(dir=library.incoming_dir, prefix=".upload-")
        try:
            size = 0
            with os.fdopen(fd, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES[suffix]:
                        limit = MAX_UPLOAD_BYTES[suffix] // MEGABYTE
                        raise HTTPException(413, f"The file is larger than {limit} MB.")
                    await run_in_threadpool(f.write, chunk)
            if not size:
                raise HTTPException(400, "The file is empty.")
            if destination.exists():
                raise already_there
            # mkstemp makes files private, but /incoming is shared with the host
            os.chmod(partial, 0o644)
            os.replace(partial, destination)
        finally:
            Path(partial).unlink(missing_ok=True)

        logger.info("Added: %s", filename)
        if suffix == ".mp3":
            enqueue(destination)
        return JSONResponse({}, status_code=201)

    return Starlette(
        routes=[
            Route("/api/songs", list_songs),
            Route("/api/songs/{name}/video", play_video),
            Route("/api/songs/{name}/retry", retry_song, methods=["POST"]),
            Route("/api/uploads/{filename}", upload, methods=["PUT"]),
            Mount("/", StaticFiles(directory=STATIC_DIR, html=True)),
        ],
        middleware=[Middleware(SameOriginMiddleware)],
        exception_handlers={HTTPException: _http_error},
    )


class WebServer:
    """Runs the web interface on a background thread."""

    def __init__(self, app: Starlette, host: str, port: int):
        # Bind here so that a port that is already taken is reported before anything starts
        self.socket = socket.create_server((host, port))
        self.port = self.socket.getsockname()[1]
        self.server = uvicorn.Server(
            # The page polls, so an access log would bury everything else
            uvicorn.Config(app, log_config=None, access_log=False, timeout_graceful_shutdown=1)
        )
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [self.socket]}, daemon=True
        )

    def start(self):
        self.thread.start()

    def stop(self):
        self.server.should_exit = True
        self.thread.join(timeout=5)
