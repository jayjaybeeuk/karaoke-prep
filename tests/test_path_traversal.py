import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

from pipeline import safe_song_name  # noqa: E402


@pytest.mark.parametrize(
    "artist, title, expected",
    [
        ("The Beatles", "Let It Be", "The Beatles - Let It Be"),
        ("AC/DC", "Back In Black", "ACDC - Back In Black"),
        ("../../../etc", "passwd", "etc - passwd"),
        ("Bad\\Artist", "Bad*Title?", "BadArtist - BadTitle"),
        ("Beyoncé", "Halo", "Beyoncé - Halo"),
        ("米津玄師", "感電", "米津玄師 - 感電"),
        ("लता", "हिन्दी", "लता - हिन्दी"),  # vowel signs are combining marks, not letters
    ],
)
def test_safe_song_name(artist, title, expected):
    assert safe_song_name(artist, title) == expected


@pytest.mark.parametrize("artist, title", [("/", "/"), ("", ""), ("   ", "   "), ("..", "..")])
def test_name_with_nothing_usable_falls_back(artist, title):
    assert safe_song_name(artist, title).startswith("unknown_song-")


def test_fallback_names_do_not_collide():
    assert safe_song_name("!!!", "???") != safe_song_name("...", "???")


def test_long_names_fit_in_a_filename_and_do_not_collide():
    a = safe_song_name("歌" * 200, "one")
    b = safe_song_name("歌" * 200, "two")
    assert a != b
    assert len(f".partial-{a}.mp4".encode()) <= 255
