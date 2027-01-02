"""Actual stream UI receives real simulated acquisition progress in both languages."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.desktop import test_capture
from tests.desktop.test_capture import setup_file, wait

desk = test_capture.desk


def test_live_language_change_preserves_capture_and_measurement(desk, tmp_path, monkeypatch):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for real live language UI")
    path, remainder, start = setup_file(desk, tmp_path, monkeypatch, 65)
    info = wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    root = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts"
    subprocess.run(
        [node, str(Path(__file__).with_name("live_english_ui.js")), str(root)],
        input=json.dumps({"start": start, "info": info}, ensure_ascii=False),
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    # The actual offline acquisition continues and records all of its points.
    assert desk._session.thread.is_alive() and not desk._session.stop.is_set()
    with path.open("ab") as fp:
        fp.write(remainder)
    assert wait(desk, lambda s: s["state"] == "complete")["points"] == 1000
