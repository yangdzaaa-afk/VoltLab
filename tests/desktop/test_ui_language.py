"""Explicit local preview selection; language never changes scientific state."""

import json

import pytest

from voltlab.desktop.app import Api
from voltlab.workflow import sessions, ui_language


@pytest.fixture
def root(monkeypatch, tmp_path):
    path = tmp_path / "Sessions"
    monkeypatch.setattr(sessions, "home", lambda: path)
    return path


def call(api, cmd, params=None):
    result = api.call(cmd, params)
    assert result["ok"], result
    return result["value"]


def test_default_and_explicit_reopen_without_touching_other_settings(root):
    a, b = Api(), Api()
    assert call(a, "readUiLanguage") == {
        "language": "zh-CN",
        "coverage": "navigation-preview",
        "warning": "",
    }
    assert not root.exists()
    call(a, "setRecordRetention", {"autoKeep": False})
    call(a, "setExportPreferences", {"formats": ["opju", "png"]})
    earlier = {p.name: p.read_bytes() for p in root.iterdir()}
    preference = call(a, "setUiLanguage", {"language": "en-navigation-preview"})
    assert call(b, "readUiLanguage") == preference
    assert call(b, "setUiLanguage", {"language": "zh-CN"})["language"] == "zh-CN"
    assert call(a, "readUiLanguage")["language"] == "zh-CN"
    assert {p.name: p.read_bytes() for p in root.iterdir() if p.name in earlier} == earlier
    assert json.loads((root / ui_language.NAME).read_text()) == {
        "version": 1,
        "language": "zh-CN",
    }
    assert not list(root.glob("*.temp"))


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {"language": "en"},
        {"language": "en-US"},
        {"language": "../en"},
        {"language": True},
        {"language": []},
        {"language": "zh-CN", "shift": 0.8},
    ],
)
def test_no_full_english_claim_or_data_in_preference(root, payload):
    api = Api()
    call(api, "setUiLanguage", {"language": "en-navigation-preview"})
    path = root / ui_language.NAME
    previous = path.read_bytes()
    assert not api.call("setUiLanguage", payload)["ok"]
    assert path.read_bytes() == previous


def test_corrupt_settings_keep_chinese_without_overwriting(root, monkeypatch):
    root.mkdir()
    path = root / ui_language.NAME
    path.write_bytes(b"{broken")
    result = call(Api(), "readUiLanguage")
    assert result["language"] == "zh-CN"
    assert result["warning"]
    assert path.read_bytes() == b"{broken"

    def interrupted(*args):
        raise OSError("simulated disk error")

    monkeypatch.setattr(ui_language.os, "replace", interrupted)
    assert not Api().call("setUiLanguage", {"language": "en-navigation-preview"})["ok"]
    assert path.read_bytes() == b"{broken"
    assert list(root.iterdir()) == [path]
