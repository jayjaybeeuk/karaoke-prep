import os
import shutil
import subprocess
import sys
import unittest
import wave
from pathlib import Path

import pytest

# Add src directory to path to import pipeline
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

import pipeline  # noqa: E402
from lyrics import LyricsUnavailableError  # noqa: E402
from pipeline import _centiseconds_to_ass, _escape_ffmpeg_path, lrc_to_ass  # noqa: E402


def test_lrc_to_ass(tmp_path: Path):
    # Setup dummy LRC file
    lrc_content = "[01:05.12]Line 1\n[01:10.00]Line 2\n[01:15.00]"
    lrc_path = tmp_path / "test.lrc"
    lrc_path.write_text(lrc_content, encoding="utf-8")

    ass_path = tmp_path / "test.ass"

    # Run the conversion
    lrc_to_ass(lrc_path, ass_path)

    # Verify the output
    assert ass_path.exists()
    ass_content = ass_path.read_text(encoding="utf-8")

    # Assert headers
    assert "[Script Info]" in ass_content
    assert "[V4+ Styles]" in ass_content
    assert "[Events]" in ass_content

    # Assert events
    events = [line for line in ass_content.splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 2, "Empty line should have been skipped in ASS events"

    # First event
    assert "0:01:05.12" in events[0]
    assert "0:01:10.00" in events[0]
    assert "Line 1" in events[0]

    # Second event
    assert "0:01:10.00" in events[1]
    assert "0:01:15.00" in events[1]
    assert "Line 2" in events[1]


def test_lrc_to_ass_injection(tmp_path: Path):
    # Setup dummy LRC file with a malicious injection
    lrc_content = "[01:05.12]Normal Line\n[01:10.00]Malicious {\\pos(0,0)}Line\n"
    lrc_path = tmp_path / "test_inj.lrc"
    lrc_path.write_text(lrc_content, encoding="utf-8")

    ass_path = tmp_path / "test_inj.ass"

    # Run the conversion
    lrc_to_ass(lrc_path, ass_path)

    # Verify the output
    assert ass_path.exists()
    ass_content = ass_path.read_text(encoding="utf-8")

    events = [line for line in ass_content.splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 2

    # Check that curly braces are removed
    assert "Malicious \\pos(0,0)Line" in events[1]
    assert "{" not in events[1]
    assert "}" not in events[1]


class TestPipeline(unittest.TestCase):
    def test_centiseconds_to_ass(self):
        """Test conversion of centiseconds to ASS format h:mm:ss.cs"""
        test_cases = [
            (0, "0:00:00.00"),
            (50, "0:00:00.50"),
            (5999, "0:00:59.99"),
            (6000, "0:01:00.00"),
            (359999, "0:59:59.99"),
            (360000, "1:00:00.00"),
            (366150, "1:01:01.50"),
            (3600000, "10:00:00.00"),
        ]

        for cs, expected in test_cases:
            with self.subTest(cs=cs):
                self.assertEqual(_centiseconds_to_ass(cs), expected)

    def test_escape_ffmpeg_path(self):
        """Test escaping of paths for FFmpeg filtergraph syntax."""
        test_cases = [
            # Normal paths
            ("normal/path/file.mp4", "normal/path/file.mp4"),
            ("path_with_underscore", "path_with_underscore"),
            # Characters that need first-level escaping only (not true, they all get second level)
            # Actually, `_escape_ffmpeg_path` applies two levels of escaping sequentially.
            # backslash -> double -> quad
            ("C:\\Windows\\Path", "C\\\\:\\\\\\\\Windows\\\\\\\\Path"),
            # : -> \: -> \\:
            ("path/with:colon", "path/with\\\\:colon"),
            # ' -> \' -> \\\'
            ("path/with'quote", "path/with\\\\\\'quote"),
            # , -> \,
            ("path/with,comma", "path/with\\,comma"),
            # ; -> \;
            ("path/with;semicolon", "path/with\\;semicolon"),
            # [ -> \[
            ("path/with[bracket", "path/with\\[bracket"),
            # ] -> \]
            ("path/with]bracket", "path/with\\]bracket"),
            # = -> \=
            ("path/with=equals", "path/with\\=equals"),
        ]

        for path, expected in test_cases:
            with self.subTest(path=path):
                self.assertEqual(_escape_ffmpeg_path(path), expected)


def convert(lrc: str, tmp_path: Path) -> list[tuple[str, str, str]]:
    """Convert LRC and return (start, end, text) for each subtitle event."""
    ass_path = tmp_path / "out.ass"
    count = lrc_to_ass(lrc, ass_path)
    fields = [
        line.split(",", 9)
        for line in ass_path.read_text(encoding="utf-8").splitlines()
        if line.startswith("Dialogue:")
    ]
    assert len(fields) == count
    return [(f[1], f[2], f[9]) for f in fields]


@pytest.mark.parametrize(
    "lrc, expected",
    [
        pytest.param(
            "[00:01.00][00:30.00]Chorus\n[00:05.00]Verse",
            [
                ("0:00:01.00", "0:00:05.00", "Chorus"),
                ("0:00:05.00", "0:00:30.00", "Verse"),
                ("0:00:30.00", "0:00:35.00", "Chorus"),
            ],
            id="repeated-line",
        ),
        pytest.param("[00:01]Hi", [("0:00:01.00", "0:00:06.00", "Hi")], id="no-fraction"),
        pytest.param("[00:01:50]Hi", [("0:00:01.50", "0:00:06.50", "Hi")], id="colon-fraction"),
        pytest.param("[00:01.5]Hi", [("0:00:01.50", "0:00:06.50", "Hi")], id="one-digit"),
        pytest.param("[00:59.999]Hi", [("0:01:00.00", "0:01:05.00", "Hi")], id="rounds-up"),
        pytest.param(
            "[offset:+1000]\n[00:05.00]Hi", [("0:00:04.00", "0:00:09.00", "Hi")], id="offset"
        ),
        pytest.param(
            "[00:05.00]<00:05.00>Hi <00:05.50>there",
            [("0:00:05.00", "0:00:10.00", "Hi there")],
            id="word-timestamps",
        ),
        pytest.param(
            "[00:05.00]Hola\n[00:05.00]Hello",
            [("0:00:05.00", "0:00:10.00", "Hola\\NHello")],
            id="shared-timestamp",
        ),
        pytest.param(
            "[00:05.00]a\\Nb", [("0:00:05.00", "0:00:10.00", "a\\\u2060Nb")], id="line-break-escape"
        ),
        pytest.param("[ar:Someone]\nnot timed", [], id="no-timed-lines"),
    ],
)
def test_lrc_formats(lrc, expected, tmp_path):
    assert convert(lrc, tmp_path) == expected


@pytest.fixture
def song(tmp_path, monkeypatch):
    """An MP3 path with the slow and networked steps of the pipeline stubbed out."""
    monkeypatch.setattr(pipeline, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(pipeline, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(pipeline, "LYRICS_PROVIDER", "lrclib")
    monkeypatch.setattr(pipeline, "STEM_ENGINE", "demucs")
    monkeypatch.setattr(pipeline, "extract_metadata", lambda p: {"artist": "A", "title": "B"})
    monkeypatch.setattr(pipeline, "separate_vocals", lambda mp3, out: mp3)
    monkeypatch.setattr(pipeline, "fetch_lyrics", lambda artist, title: "[00:01.00]Online")
    monkeypatch.setattr(pipeline, "generate_video", lambda audio, lrc, out: None)
    mp3 = tmp_path / "song.mp3"
    mp3.touch()
    return mp3


def cached_lyrics() -> Path:
    return pipeline.CACHE_DIR / "A - B" / "lyrics.lrc"


def test_failed_lookup_is_not_cached_or_rendered(song, monkeypatch):
    def unavailable(artist, title):
        raise LyricsUnavailableError("down")

    rendered = []
    monkeypatch.setattr(pipeline, "fetch_lyrics", unavailable)
    monkeypatch.setattr(pipeline, "generate_video", lambda *args: rendered.append(args))

    with pytest.raises(LyricsUnavailableError):
        pipeline.process_song(song)
    assert not cached_lyrics().exists()
    assert not rendered


def test_empty_cached_lyrics_are_looked_up_again(song):
    cached_lyrics().parent.mkdir(parents=True)
    cached_lyrics().touch()
    pipeline.process_song(song)
    assert cached_lyrics().read_text() == "[00:01.00]Online"


def test_supplied_lrc_wins_and_loses_its_bom(song):
    song.with_suffix(".lrc").write_bytes("\ufeff[00:01.00]Mine".encode("utf-8"))
    pipeline.process_song(song)
    assert cached_lyrics().read_text(encoding="utf-8") == "[00:01.00]Mine"


def test_local_provider_never_goes_online(song, monkeypatch):
    monkeypatch.setattr(pipeline, "LYRICS_PROVIDER", "local")
    monkeypatch.setattr(pipeline, "fetch_lyrics", lambda *_: pytest.fail("went online"))
    pipeline.process_song(song)
    assert not cached_lyrics().exists()


@pytest.mark.parametrize("gpu", [False, True])
def test_demucs_command(tmp_path, monkeypatch, gpu):
    commands = []

    def fake_run(cmd, check):
        commands.append(cmd)
        stem_dir = Path(cmd[cmd.index("-o") + 1]) / "htdemucs" / "song"
        stem_dir.mkdir(parents=True)
        (stem_dir / "no_vocals.wav").write_text("audio")

    monkeypatch.setattr(pipeline, "STEM_ENGINE", "demucs")
    monkeypatch.setattr(pipeline, "GPU", gpu)
    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)

    result = pipeline.separate_vocals(Path("song.mp3"), tmp_path)

    assert result == tmp_path / "htdemucs" / "song" / "no_vocals.wav"
    assert result.read_text() == "audio"
    assert commands[0][0] == sys.executable
    assert ("-d" in commands[0]) is not gpu


def test_interrupted_separation_leaves_no_cache_hit(tmp_path, monkeypatch):
    def killed(cmd, check):
        stem_dir = Path(cmd[cmd.index("-o") + 1]) / "htdemucs" / "song"
        stem_dir.mkdir(parents=True)
        (stem_dir / "no_vocals.wav").write_text("trunc")
        raise subprocess.CalledProcessError(-9, cmd)

    monkeypatch.setattr(pipeline, "STEM_ENGINE", "demucs")
    monkeypatch.setattr(pipeline.subprocess, "run", killed)
    with pytest.raises(subprocess.CalledProcessError):
        pipeline.separate_vocals(Path("song.mp3"), tmp_path)
    assert pipeline._cached_instrumental(tmp_path) is None


def test_failed_render_leaves_no_video(tmp_path, monkeypatch):
    def killed(cmd, check):
        Path(cmd[-1]).write_text("trunc")
        raise subprocess.CalledProcessError(-9, cmd)

    monkeypatch.setattr(pipeline.subprocess, "run", killed)
    audio = tmp_path / "a.wav"
    audio.touch()
    media = tmp_path / "media"
    with pytest.raises(subprocess.CalledProcessError):
        pipeline.generate_video(audio, tmp_path / "none.lrc", media / "out.mp4")
    assert list(media.iterdir()) == []


def test_unknown_stem_engine_is_rejected(monkeypatch):
    monkeypatch.setattr(pipeline, "STEM_ENGINE", "demux")
    with pytest.raises(RuntimeError, match="STEM_ENGINE"):
        pipeline.check_environment()


def ffmpeg_can_render() -> bool:
    if not shutil.which("ffmpeg"):
        return False
    filters = subprocess.run(["ffmpeg", "-filters"], capture_output=True, text=True).stdout
    return " ass " in filters


@pytest.mark.skipif(not ffmpeg_can_render(), reason="needs an ffmpeg built with libass")
@pytest.mark.parametrize("lyrics", ["", "[00:01.00]Hello"])
def test_video_is_as_long_as_the_audio(tmp_path, lyrics):
    # Awkward characters for the filtergraph. Windows doesn't allow colons in filenames, but
    # its absolute paths have one after the drive letter anyway.
    name = "it's [a], test" if os.name == "nt" else "it's [a], test: 1"
    audio = tmp_path / f"{name}.wav"
    with wave.open(str(audio), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", ""))
        wav.writeframes(bytes(2 * 8000 * 5))
    lrc = tmp_path / f"{name}.lrc"
    lrc.write_text(lyrics)
    video = tmp_path / "out.mp4"

    pipeline.generate_video(audio, lrc, video)

    info = subprocess.run(["ffmpeg", "-i", str(video)], capture_output=True, text=True).stderr
    duration = info.split("Duration: ")[1].split(",")[0]
    assert duration.startswith("00:00:05.0")


if __name__ == "__main__":
    unittest.main()
