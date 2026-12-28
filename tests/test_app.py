import os
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

import app  # noqa: E402
import pipeline  # noqa: E402


def test_default_folders_can_be_overridden(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "environ", {"MEDIA_DIR": "elsewhere", "PATH": "/bin"})
    app.set_up_environment(tmp_path)
    assert os.environ["INCOMING_DIR"] == str(tmp_path / "incoming")
    assert os.environ["CACHE_DIR"] == str(tmp_path / "cache")
    assert os.environ["MEDIA_DIR"] == "elsewhere"
    bundled, rest = os.environ["PATH"].split(os.pathsep, 1)
    assert Path(bundled).name == "bin"
    assert rest == "/bin"


def test_only_one_copy_can_run(tmp_path):
    first = app.take_lock(tmp_path / "home" / ".lock")
    assert first
    assert app.take_lock(tmp_path / "home" / ".lock") is None
    first.close()
    again = app.take_lock(tmp_path / "home" / ".lock")
    assert again
    again.close()


def test_uses_another_port_if_the_usual_one_is_taken():
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = taken.getsockname()[1]
        assert app.free_port(port) == 0
    assert app.free_port(port) == port


@pytest.mark.parametrize("frozen, expected", [(False, ["-m", "demucs"]), (True, ["--demucs"])])
def test_packaged_app_runs_demucs_through_itself(monkeypatch, frozen, expected):
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    assert pipeline._demucs_command() == [sys.executable, *expected]


def test_knows_whether_the_model_is_downloaded(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "STEM_ENGINE", "demucs")
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_CACHE", str(tmp_path))
    assert not pipeline.model_is_downloaded()
    snapshot = tmp_path / "models--adefossez--HTDemucs" / "snapshots" / "abc"
    snapshot.mkdir(parents=True)
    (snapshot / "model.safetensors").touch()
    assert pipeline.model_is_downloaded()
