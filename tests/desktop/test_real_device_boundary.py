"""Real desktop routing with fake USB driver: no actual instrument access."""

import pytest

from tests.desktop import test_instrument
from tests.experiments.test_station import setup_row
from voltlab.desktop.controllers import capture

bench = test_instrument.bench


@pytest.mark.parametrize(
    "unsupported",
    [
        {"row": setup_row("lsv")},
        {"method": "LSV"},
        {"charge": 1.0},
        {"stopCondition": {"chargeLimitC": 1.0}},
        {"sample": "real electrolysis"},
    ],
)
def test_sample_parameters_must_not_start_unrelated_device_check(bench, monkeypatch, unsupported):
    api, _ = bench
    calls = []

    def fake_candidates():
        calls.append("enumerate")
        return ["COM8"]

    monkeypatch.setattr(capture, "candidates", fake_candidates)
    response = api.call("instrumentStart", dict(test_instrument.PAYLOAD, **unsupported))
    assert not response["ok"]
    assert "未支持" in response["error"]
    assert not calls and api._session is None and not api._capture.pending
