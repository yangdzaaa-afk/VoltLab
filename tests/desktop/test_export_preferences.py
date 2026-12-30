"""The real desktop preference route must not misrepresent OPJU capability."""

import json

import pytest

from voltlab.desktop.app import COMMANDS, Api
from voltlab.workflow import export_preferences, sessions


@pytest.fixture
def root(monkeypatch, tmp_path):
    path = tmp_path / "Sessions"
    monkeypatch.setattr(sessions, "home", lambda: path)
    return path


def call(api, command, p=None):
    result = api.call(command, p)
    assert result["ok"], result
    return result["value"]


def test_default_native_project_is_a_choice_not_a_claim(root, monkeypatch):
    from voltlab.reporting.origin import runtime

    monkeypatch.setattr(runtime.standalone_route, "_backend", lambda: None)
    monkeypatch.setattr(runtime, "unavailable", lambda: "独立组件尚未可用")
    profile = call(Api(), "readExportPreferences")
    assert profile["formats"] == ["opju"]
    assert profile["available"] == ["png", "svg", "pdf", "xlsx"]
    assert "尚未" in profile["unavailable"]["opju"]
    assert all(fmt in COMMANDS for fmt in profile["available"])
    assert not Api().call("opju", {})["ok"]
    assert not root.exists()


def test_explicit_preferences_reopen_and_do_not_modify_other_settings(root):
    a, b = Api(), Api()
    call(a, "setRecordRetention", {"autoKeep": False})
    files_before = {p.name: p.read_bytes() for p in root.iterdir()}
    saved = call(a, "setExportPreferences", {"formats": ["xlsx", "opju", "png"]})
    assert saved["formats"] == ["opju", "png", "xlsx"]
    assert call(b, "readExportPreferences") == saved
    assert not call(b, "recordRetention")["autoKeep"]
    assert {p.name: p.read_bytes() for p in root.iterdir() if p.name in files_before} == files_before
    assert json.loads((root / export_preferences.NAME).read_text()) == {
        "version": 1,
        "formats": ["opju", "png", "xlsx"],
    }
    assert not list(root.glob("*.temp"))


@pytest.mark.parametrize(
    "payload",
    [
        {"formats": []},
        {"formats": ["PNG"]},
        {"formats": ["png", "png"]},
        {"formats": ["csv"]},
        {"formats": ["../../file"]},
        {"formats": "png"},
        {"formats": [True]},
        {"formats": [{"png": True}]},
        {"formats": ["svg"], "autoKeep": True},
        {"formats": ["pdf"], "available": ["opju"]},
        None,
    ],
)
def test_invalid_choices_never_overwrite_saved_preference(root, payload):
    api = Api()
    call(api, "setExportPreferences", {"formats": ["pdf"]})
    path = root / export_preferences.NAME
    original = path.read_bytes()
    assert not api.call("setExportPreferences", payload)["ok"]
    assert path.read_bytes() == original


@pytest.mark.parametrize("data", [b"broken", b'{"version":true,"formats":["png"]}', b"\xff"])
def test_corrupt_preference_is_not_silently_overwritten(root, data):
    root.mkdir()
    path = root / export_preferences.NAME
    path.write_bytes(data)
    result = call(Api(), "readExportPreferences")
    assert result["formats"] == ["opju"]
    assert result["warning"]
    assert path.read_bytes() == data


def test_staged_write_failure_keeps_original(root, monkeypatch):
    api = Api()
    call(api, "setExportPreferences", {"formats": ["svg"]})
    target = root / export_preferences.NAME
    before = target.read_bytes()

    def failed(*_args):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(export_preferences.os, "replace", failed)
    assert not api.call("setExportPreferences", {"formats": ["pdf"]})["ok"]
    assert target.read_bytes() == before
    assert list(root.iterdir()) == [target]
