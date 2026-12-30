"""Exercise the production JS anchor/scope state with a deterministic bridge."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="Node is required for the UI contract")
def test_window_and_sample_annotation_transaction():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(
        [NODE, str(root / "tests/desktop/anchor_rebase_ui.js"), str(root)], check=True, timeout=20
    )
