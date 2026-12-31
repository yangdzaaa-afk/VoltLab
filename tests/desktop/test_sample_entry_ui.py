"""Sample and fixture selection use the real workstation JS event callbacks."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_sample_entry_ui():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for offline UI execution")
    here = Path(__file__).resolve().parent
    ui = here.parents[1] / "voltlab" / "ui"
    subprocess.run([node, str(here / "sample_entry_ui.js"), str(ui)], check=True)
