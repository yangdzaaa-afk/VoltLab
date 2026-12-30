"""Non-destructive per-selection drafts; explicit save is the only persistence."""

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.desktop.app import Api
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def test_real_recipe_state_ignores_late_validation_and_resets_without_writes():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is optional; Windows can verify via actual WebView")
    root = Path(__file__).resolve().parents[2]
    for name in ("recipe_drafts.js", "recipe_dialog_race.js"):
        subprocess.run([node, str(root / "tests/workflow" / name), str(root)], check=True)


def test_static_validation_preview_and_explicit_save_only_selected_items(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "records")
    x = np.linspace(-0.2, 0.2, 10)
    n = TraceName("A")
    n.technique = "LSV"
    a = (n, ("E", x.copy(), np.linspace(-0.005, 0.005, 10), None))
    n = TraceName("B")
    n.technique = "LSV"
    b = (n, ("E", x.copy(), np.linspace(-0.001, 0.001, 10), None))
    api = Api()
    api._add([a, b])
    original = [data[2].copy() for _, data in api._items]
    options = dict(mode="raw", basis="original", limit=100, paper={"unit": "A"})
    one = [dict(op="multiply", value="2")]
    two = [dict(op="multiply", value="2"), dict(op="offset", value="0.001")]
    req = dict(ids=[0], o=dict(options, recipe=one))
    assert api.call("checkRecipe", req)["ok"]
    req = dict(ids=[0], o=dict(options, recipe=two))
    assert api.call("checkRecipe", req)["ok"]
    assert api.call("preview", req)["ok"]
    assert not sessions.home().exists()
    # Saving B while A has an unsaved processed view must save B alone.
    clean = dict(ids=[1], o=dict(options))
    result = api.call("snapshot", clean)
    assert result["ok"], result
    path = sessions.home() / result["value"]
    records, settings, status = sessions.load(path)
    assert status == "complete" and len(records) == 1 and str(records[0][0]) == "B"
    assert not settings.get("recipe")
    np.testing.assert_allclose(records[0][1][2], original[1])
    # A still has only a draft. Use explicit save for A; its raw arrays remain intact.
    result = api.call("snapshot", req)
    assert result["ok"], result
    records, settings, _ = sessions.load(sessions.home() / result["value"])
    assert len(records) == 1 and str(records[0][0]) == "A"
    assert settings["recipe"] == two
    np.testing.assert_allclose(records[0][1][2], original[0])
    processed = prepare(records, settings)[1][0][2]
    np.testing.assert_allclose(processed, 2 * original[0] + 0.001)
    for i, (_, data) in enumerate(api._items):
        np.testing.assert_allclose(data[2], original[i])
