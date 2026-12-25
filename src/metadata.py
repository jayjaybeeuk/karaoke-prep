"""Extract metadata (artist, title, etc.) from MP3 files."""

import logging
from pathlib import Path
from mutagen import MutagenError
from mutagen.easyid3 import EasyID3

logger = logging.getLogger(__name__)


def extract_metadata(mp3_path: Path) -> dict:
    """Extract artist and title from MP3 ID3 tags."""
    meta = {"artist": "Unknown", "title": mp3_path.stem}

    try:
        # Optimization: Use EasyID3 instead of MP3.
        # MP3 loads the entire file structure (MPEG frame headers) to calculate the duration,
        # bitrate, etc., which is relatively slow.
        # EasyID3 only loads the ID3 tags, providing a measurable speedup for metadata extraction.
        tags = EasyID3(str(mp3_path))
        for key in ("artist", "title", "album"):
            # Tags can be present but blank; keep the default in that case.
            value = next((v.strip() for v in tags.get(key, []) if v.strip()), None)
            if value:
                meta[key] = value
    except (MutagenError, IOError) as e:
        logger.warning(f"Could not read tags from {mp3_path.name}: {e}")

    return meta
