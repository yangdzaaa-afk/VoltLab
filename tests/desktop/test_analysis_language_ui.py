"""Run production analysis selection and export-table controls against a synthetic bridge."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="Node is required to exercise analysis UI controls")
def test_analysis_localization_leaves_values_recipe_and_protocol_keys_unchanged():
    root = Path(__file__).resolve().parents[2]
    subprocess.run(
        [NODE, str(root / "tests/desktop/analysis_language_ui.js"), str(root)],
        check=True,
        timeout=20,
    )
