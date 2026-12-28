"""Main processing pipeline: metadata → lyrics → stems → video."""

import concurrent.futures
import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import wave
from pathlib import Path

from lyrics import fetch_lyrics
from metadata import extract_metadata

logger = logging.getLogger(__name__)

MEDIA_DIR = Path(os.environ.get("MEDIA_DIR", "/media"))
CACHE_DIR = Path(os.environ.get("CACHE_DIR", "/cache"))
STEM_ENGINE = os.environ.get("STEM_ENGINE", "demucs").strip().lower()
LYRICS_PROVIDER = os.environ.get("LYRICS_PROVIDER", "lrclib").strip().lower()
GPU = os.environ.get("GPU", "false").strip().lower() in ("1", "true", "yes", "on")

STEM_ENGINES = ("demucs", "spleeter")
LYRICS_PROVIDERS = ("lrclib", "local")

# The desktop app has no console, so on Windows each child process would open one
NO_WINDOW = (
    {"creationflags": subprocess.CREATE_NO_WINDOW}
    if sys.platform == "win32" and getattr(sys, "frozen", False)
    else {}
)

# Leaves room for an extension or temp prefix within the usual 255-byte filename limit.
MAX_NAME_BYTES = 200

# ⚡ Bolt Optimization: Pre-compile regex at the module level to avoid redundant compilation
# overhead during each function call.
# [mm:ss], [mm:ss.xx], [mm:ss.xxx] and [mm:ss:xx] are all in common use.
LRC_TIMESTAMP = re.compile(r"\s*\[(\d+):(\d{1,2})(?:[.:](\d{1,3}))?\]")
LRC_OFFSET = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]", re.IGNORECASE | re.MULTILINE)
# Per-word timings from "enhanced" LRC files, e.g. <00:12.34>
LRC_WORD_TIMESTAMP = re.compile(r"<\d+:\d{1,2}(?:[.:]\d{1,3})?>")
# Backslash sequences that libass interprets outside of {} override blocks
ASS_ESCAPE = re.compile(r"\\(?=[Nnh])")

ASS_HEADER = (
    "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n\n"
    "[V4+ Styles]\nFormat: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,"
    "OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,"
    "Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
    "Style: Default,Arial,64,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
    "-1,0,0,0,100,100,0,0,1,3,1,2,50,50,50,1\n\n"
    "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text"
)


def check_environment():
    """Fail early, with a useful message, on configuration that can never work."""
    if STEM_ENGINE not in STEM_ENGINES:
        raise RuntimeError(f"STEM_ENGINE must be one of {STEM_ENGINES}, got {STEM_ENGINE!r}")
    if LYRICS_PROVIDER not in LYRICS_PROVIDERS:
        raise RuntimeError(
            f"LYRICS_PROVIDER must be one of {LYRICS_PROVIDERS}, got {LYRICS_PROVIDER!r}"
        )
    if STEM_ENGINE == "spleeter" and not shutil.which("spleeter"):
        raise RuntimeError("STEM_ENGINE=spleeter but the spleeter command is not installed")
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is not installed")
    filters = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        check=True,
        **NO_WINDOW,
    ).stdout
    if not re.search(r"^\s*\S+\s+ass\s", filters, re.MULTILINE):
        raise RuntimeError("ffmpeg was built without libass, so it cannot render lyrics")


def safe_song_name(artist: str, title: str) -> str:
    """Build a name for the song that is safe to use as a file or directory name."""
    raw_name = unicodedata.normalize("NFC", f"{artist} - {title}")
    # Keep letters, marks and numbers from any script. Path separators, dots and other
    # punctuation are dropped, which is what prevents path traversal.
    safe_name = "".join(
        c for c in raw_name if c in "_- " or unicodedata.category(c)[0] in "LMN"
    ).strip()

    digest = hashlib.sha256(raw_name.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    # If nothing but dashes/spaces is left, use a fallback that is still unique to the song
    if not safe_name.replace("-", "").strip():
        return f"unknown_song-{digest}"
    encoded = safe_name.encode("utf-8")
    if len(encoded) > MAX_NAME_BYTES:
        safe_name = f"{encoded[:MAX_NAME_BYTES].decode('utf-8', 'ignore').strip()}-{digest}"
    return safe_name


def process_song(mp3_path: Path) -> Path:
    """Full pipeline: MP3 → karaoke video."""
    logger.info("Processing: %s", mp3_path.name)

    # 1. Extract metadata
    meta = extract_metadata(mp3_path)
    artist = meta.get("artist", "Unknown")
    title = meta.get("title", mp3_path.stem)
    safe_name = safe_song_name(artist, title)

    output_path = MEDIA_DIR / f"{safe_name}.mp4"
    if output_path.exists():
        logger.info("Output video already exists: %s", output_path)
        return output_path

    song_cache = CACHE_DIR / safe_name
    song_cache.mkdir(parents=True, exist_ok=True)
    lrc_path = song_cache / "lyrics.lrc"

    # ⚡ Bolt Optimization: Run the lyrics lookup (network) alongside vocal separation (CPU).
    # Separation stays on the calling thread: an executor thread would block interpreter
    # shutdown until Demucs finished.
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future_lyrics = executor.submit(resolve_lyrics, mp3_path, lrc_path, artist, title)
        instrumental_path = _cached_instrumental(song_cache) or separate_vocals(
            mp3_path, song_cache
        )
        future_lyrics.result()

    # 4. Generate karaoke video
    generate_video(instrumental_path, lrc_path, output_path)

    logger.info("Done: %s", output_path)
    return output_path


def resolve_lyrics(mp3_path: Path, lrc_path: Path, artist: str, title: str):
    """Put the song's synced lyrics at lrc_path, if any can be found."""
    # A .lrc supplied next to the MP3 always wins, including over cached lyrics.
    user_lrc = mp3_path.with_suffix(".lrc")
    if user_lrc.is_file():
        logger.info("Using supplied lyrics: %s", user_lrc)
        raw = user_lrc.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            logger.warning("%s is not valid UTF-8; some characters will be wrong", user_lrc)
            text = raw.decode("utf-8-sig", errors="replace")
        lrc_path.write_text(text, encoding="utf-8")
        return

    # An empty file is not a hit: older versions wrote one whenever a lookup failed.
    if lrc_path.exists() and lrc_path.stat().st_size > 0:
        logger.info("Using cached lyrics: %s", lrc_path)
        return

    lyrics = fetch_lyrics(artist, title) if LYRICS_PROVIDER == "lrclib" else None
    if lyrics:
        lrc_path.write_text(lyrics, encoding="utf-8")
        logger.info("Lyrics saved: %s", lrc_path)
    else:
        logger.warning("No synced lyrics found for %s - %s", artist, title)


def _cached_instrumental(song_cache: Path) -> Path | None:
    # The stem's directory is named after the source file, which may have been renamed since.
    pattern = "htdemucs/*/no_vocals.wav" if STEM_ENGINE == "demucs" else "*/accompaniment.wav"
    cached = next(song_cache.glob(pattern), None)
    if cached:
        logger.info("Using cached instrumental: %s", cached)
    return cached


def model_is_downloaded() -> bool:
    """Whether the vocal removal model is here, or has to be downloaded for the first song."""
    if STEM_ENGINE != "demucs":
        return True
    from huggingface_hub.constants import HF_HUB_CACHE

    model = Path(HF_HUB_CACHE, "models--adefossez--HTDemucs")
    return any(model.glob("snapshots/*/*.safetensors"))


def _demucs_command() -> list[str]:
    # In the desktop app, sys.executable is the app itself (see app.py)
    if getattr(sys, "frozen", False):
        return [sys.executable, "--demucs"]
    return [sys.executable, "-m", "demucs"]


def separate_vocals(mp3_path: Path, output_dir: Path) -> Path:
    """Run stem separation and return path to instrumental."""
    # Separate into a temp directory and move the result into place once it is complete, so
    # an interrupted run can't leave a truncated file that later looks like a cache hit.
    with tempfile.TemporaryDirectory(dir=output_dir, prefix=".partial-") as tmp:
        if STEM_ENGINE == "demucs":
            result = Path("htdemucs") / mp3_path.stem / "no_vocals.wav"
            cmd = [
                *_demucs_command(),
                "-n",
                "htdemucs",
                "--two-stems",
                "vocals",
                "-o",
                tmp,
                # ⚡ Bolt Optimization: Use multiprocessing (-j) to drastically speed up
                # CPU-bound Demucs stem separation by fully utilizing available CPU cores.
                "-j",
                str(os.cpu_count() or 1),
            ]
            if not GPU:
                # Demucs picks CUDA by itself when it is available
                cmd += ["-d", "cpu"]
            cmd.append(str(mp3_path))
        else:
            result = Path(mp3_path.stem) / "accompaniment.wav"
            cmd = ["spleeter", "separate", "-o", tmp, "-p", "spleeter:2stems", str(mp3_path)]

        subprocess.run(cmd, check=True, **NO_WINDOW)

        final = output_dir / result
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(Path(tmp) / result, final)
    return final


def _escape_ffmpeg_path(path: str) -> str:
    """Escape file path for FFmpeg filtergraph syntax."""
    # ⚡ Bolt Optimization: Combine first and second level escaping into a single pass to avoid
    # redundant string allocations and iterations. Use chained `.replace()` calls because
    # it is measurably faster in Python for escaping multiple characters.
    return (
        path.replace("\\", "\\\\\\\\")
        .replace(":", "\\\\:")
        .replace("'", "\\\\\\'")
        .replace(",", "\\,")
        .replace(";", "\\;")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("=", "\\=")
    )


def _wav_duration(path: Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as wav:
            return wav.getnframes() / wav.getframerate()
    except (wave.Error, EOFError):
        return None


def generate_video(audio_path: Path, lrc_path: Path, output_path: Path):
    """Render karaoke video with lyrics overlay using FFmpeg."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    has_lyrics = False
    ass_path = lrc_path.with_suffix(".ass")
    if lrc_path.exists():
        has_lyrics = lrc_to_ass(lrc_path, ass_path) > 0
        if not has_lyrics:
            logger.warning("No timed lines in %s; rendering without lyrics", lrc_path)

    # ⚡ Bolt Optimization: Drop framerate to 1 fps if there are no lyrics (static black screen)
    # This significantly reduces rendering time for unsynced tracks.
    fps = 30 if has_lyrics else 1

    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "warning",
        "-f",
        "lavfi",
        "-i",
        f"color=c=black:s=1920x1080:r={fps}",
        "-i",
        str(audio_path),
    ]

    if has_lyrics:
        # ⚡ Bolt Optimization: Only apply the ASS filter if lyrics exist to avoid overhead.
        cmd.extend(["-vf", f"ass={_escape_ffmpeg_path(str(ass_path))}"])

    # -shortest alone overshoots by up to ~30s at 1 fps, so also give the exact length.
    duration = _wav_duration(audio_path)
    if duration:
        cmd.extend(["-t", f"{duration:.3f}"])

    # Render to a temp name so a failed or interrupted run can't be mistaken for a finished video
    partial_path = output_path.with_name(f".partial-{output_path.name}")
    cmd.extend(
        [
            "-shortest",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",  # ⚡ Bolt Optimization: ultrafast drastically reduces render time.
            # ⚡ Bolt Optimization: tune stillimage speeds up encoding for static video.
            "-tune",
            "stillimage",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(partial_path),
        ]
    )
    try:
        subprocess.run(cmd, check=True, **NO_WINDOW)
        os.replace(partial_path, output_path)
    finally:
        partial_path.unlink(missing_ok=True)


def lrc_to_ass(content: str | Path, ass_path: Path) -> int:
    """Convert LRC lyrics to ASS subtitle format. Returns the number of subtitle events."""
    if isinstance(content, Path):
        content = content.read_text(encoding="utf-8")

    # A positive offset means the lyrics should appear sooner
    offset = LRC_OFFSET.search(content)
    offset_cs = round(int(offset.group(1)) / 10) if offset else 0

    # Keyed by start time: lines sharing a timestamp (e.g. a translation) are shown together
    lines: dict[int, list[str]] = {}
    for line in content.splitlines():
        # A repeated line can carry several timestamps: [00:10.00][01:10.00]Chorus
        starts = []
        pos = 0
        while m := LRC_TIMESTAMP.match(line, pos):
            minutes, seconds, fraction = m.groups()
            cs = round(int((fraction or "0").ljust(3, "0")) / 10)
            starts.append(max(0, (int(minutes) * 60 + int(seconds)) * 100 + cs - offset_cs))
            pos = m.end()
        if not starts:
            continue

        text = LRC_WORD_TIMESTAMP.sub("", line[pos:])
        # Sanitize text to prevent ASS subtitle tag injection
        text = text.replace("{", "").replace("}", "").strip()
        # A word joiner after the backslash stops libass reading it as a line break
        text = ASS_ESCAPE.sub("\\\\\u2060", text)
        for start in starts:
            texts = lines.setdefault(start, [])
            if text:
                texts.append(text)

    # Repeated lines mean timestamps aren't necessarily in file order
    timeline = sorted(lines.items())
    events = []
    for i, (start, texts) in enumerate(timeline):
        if not texts:
            continue
        end = timeline[i + 1][0] if i + 1 < len(timeline) else start + 500
        events.append(
            f"Dialogue: 0,{_centiseconds_to_ass(start)},{_centiseconds_to_ass(end)},"
            f"Default,,0,0,0,,{'\\N'.join(texts)}"
        )

    ass_path.write_text("\n".join([ASS_HEADER, *events]), encoding="utf-8")
    return len(events)


def _centiseconds_to_ass(cs: int) -> str:
    # Whole centiseconds, so rounding can never produce an invalid ":60.00"
    minutes, cs = divmod(cs, 6000)
    hours, minutes = divmod(minutes, 60)
    return "%d:%02d:%02d.%02d" % (hours, minutes, *divmod(cs, 100))
