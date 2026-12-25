"""Fetch synced lyrics from LRCLIB."""

import logging

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

logger = logging.getLogger(__name__)

LRCLIB_BASE = "https://lrclib.net/api"

# ⚡ Bolt Optimization: Use a session to pool and reuse TCP/TLS connections.
# This significantly speeds up subsequent requests, avoiding the overhead of
# establishing a new connection on every lyrics fetch.
session = requests.Session()
session.mount(
    "https://",
    HTTPAdapter(
        max_retries=Retry(
            total=3,
            backoff_factor=1,
            status_forcelist=(429, 500, 502, 503, 504),
            raise_on_status=False,
            # A long Retry-After would stall the whole queue.
            respect_retry_after_header=False,
        )
    ),
)


class LyricsUnavailableError(Exception):
    """The lookup itself failed, so we don't know whether lyrics exist."""


def fetch_lyrics(artist: str, title: str) -> str | None:
    """Look up synced lyrics on LRCLIB.

    Returns the LRC string, or None if LRCLIB has no synced lyrics for the song.
    Raises LyricsUnavailableError if LRCLIB could not give an answer.
    """
    try:
        resp = session.get(
            f"{LRCLIB_BASE}/get",
            params={"artist_name": artist, "track_name": title},
            timeout=10,
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        data = resp.json()
    except requests.exceptions.RequestException as e:
        raise LyricsUnavailableError(f"LRCLIB lookup failed: {e}") from e

    synced = data.get("syncedLyrics")
    if synced:
        return synced
    if data.get("plainLyrics"):
        # Can't use unsynced lyrics for karaoke timing
        logger.info("Only plain (unsynced) lyrics found for %s - %s", artist, title)
    return None
