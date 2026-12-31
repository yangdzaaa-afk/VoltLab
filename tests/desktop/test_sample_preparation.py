"""Exercise the production WebView bridge and preserve the bench-only boundary."""

import pytest
import serial
from serial.tools import list_ports

from tests.experiments.test_sample_preparation import prep, row
from voltlab.desktop.app import Api


@pytest.mark.parametrize(
    "method,fields",
    [
        ("cv", {"ei": ".8", "el": ".6", "eh": "1", "pn": "p", "cl": "2", "endE": ".75"}),
        ("lsv", {"ei": "1", "ef": ".6"}),
        ("it", {"ei": ".5", "duration": "60", "dt": ".1", "charge": "1.5"}),
    ],
)
def test_wave_bridge_exposes_nominal_sample_plan_without_run_authority(method, fields, monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("offline preview must not access or enumerate devices")

    monkeypatch.setattr(serial, "Serial", blocked)
    monkeypatch.setattr(list_ports, "comports", blocked)
    plan = row(method, **fields)
    api = Api()
    try:
        result = api.call("wave", dict(plan, paper={"font": "DejaVu Sans"}))
        assert result["ok"], result
        report = result["value"]
        assert report["samplePreparation"] == prep(plan)
        assert report["nativeProgram"]["sampleAllowed"] is False
        assert report["coordinateAudit"]["dispatchable"] is False
        assert api._session is None and api._capture.plan_offer is None
    finally:
        api._shutdown()
