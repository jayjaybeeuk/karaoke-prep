"""Check a built app by having it make a video from a generated song.

Usage: python packaging/check_build.py [dist folder]
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import imageio_ffmpeg
from mutagen.easyid3 import EasyID3

dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist").resolve()
if sys.platform == "darwin":
    executable = dist / "Karaoke Prep.app" / "Contents" / "MacOS" / "Karaoke Prep"
else:
    executable = dist / "Karaoke Prep" / "Karaoke Prep.exe"

work = Path(tempfile.mkdtemp(prefix="karaoke-self-test-"))
song = work / "tone.mp3"
subprocess.run(
    [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=440:d=10",
        str(song),
    ],
    check=True,
)
tags = EasyID3(song)
tags["artist"], tags["title"] = "Test", "Tone"
tags.save(song)
song.with_suffix(".lrc").write_text("[00:01.00]Hello こんにちは\n", encoding="utf-8")

environment = os.environ | {"KARAOKE_HOME": str(work / "home"), "LYRICS_PROVIDER": "local"}
result = subprocess.run([str(executable), "--self-test", str(song)], env=environment, timeout=900)

log = work / "home" / "app.log"
if log.is_file():
    sys.stdout.buffer.write(log.read_bytes()[-20_000:])
video = work / "home" / "media" / "Test - Tone.mp4"
if result.returncode or not video.is_file():
    sys.exit(f"\nSelf-test failed (exit code {result.returncode})")
print(f"\nSelf-test passed: {video}")
