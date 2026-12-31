"""Sample and fixture selection use the real workstation JS event callbacks."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_sample_entry_ui():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for offline UI execution")
    here = Path(__file__).resolve().parent
    ui = here.parents[1] / "voltlab" / "ui"
    subprocess.run([node, str(here / "sample_entry_ui.js"), str(ui)], check=True)


def test_sample_ui_consumes_real_plan_offer(tmp_path):
    import json

    from tests.desktop.test_sample_route import Replay, call, design
    from voltlab.desktop.app import Api

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for offline UI execution")
    row = design()
    binding = Replay(row, None)
    api = Api(sample_binding=binding)
    try:
        assert "sample" in call(api, "instrumentPlanTargets", {"method": "it"})
        offer = call(api, "instrumentPlanReview", {"row": row, "scope": "sample"})
        assert binding.wire.at == 0
        snapshot = tmp_path / "offer.json"
        snapshot.write_text(json.dumps(dict(draft=row, offer=offer)), encoding="utf-8")
        here = Path(__file__).resolve().parent
        ui = here.parents[1] / "voltlab" / "ui"
        subprocess.run([node, str(here / "sample_entry_ui.js"), str(ui), str(snapshot)], check=True)
        assert binding.wire.at == 0
    finally:
        api._shutdown()
