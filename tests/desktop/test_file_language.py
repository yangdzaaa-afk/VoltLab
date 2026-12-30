"""Bilingual, entrypoint-level controller checks without a native device."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(not NODE, reason="Node.js is required for controller replay")
def test_file_history_retention_conversion_and_export_in_both_languages():
    subprocess.run(
        [NODE, str(Path(__file__).with_name("file_language_replay.js")), str(ROOT)],
        check=True,
        timeout=20,
    )


@pytest.mark.skipif(not NODE, reason="Node.js is required for controller replay")
def test_existing_library_language_switch_preserves_selected_data_and_view():
    subprocess.run(
        [NODE, str(Path(__file__).with_name("library_language_replay.js")), str(ROOT)],
        check=True,
        timeout=15,
    )
