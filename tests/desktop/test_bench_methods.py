"""The desktop never substitutes a different hardware method."""

from unittest.mock import Mock

import pytest

from voltlab.desktop.app import Api
from voltlab.desktop.controllers import bench_methods as bench
from voltlab.desktop.controllers import capture, planning
from voltlab.formats.chi_archive import NUMBER


def test_all_design_methods_have_exactly_one_station_status():
    _, methods, _, codes, _, _, checks, limits = planning.catalog(None, None, None)
    all_methods = {codes.get(key, key.upper()) for key in methods}
    listed = [*bench.INPUTS, *checks, *limits]
    assert len(listed) == len(set(listed)) == 31
    assert set(listed) == all_methods == set(NUMBER)
    assert set(limits) == {"CP", "CPCR", "ISTEP", "PSA", "BE", "HMV"}
    assert all(set(row) == {"title", "why", "trial"} and all(row.values()) for row in limits.values())
    assert "外接假电池" in limits["CP"]["title"] and "拒绝内置" in limits["CP"]["why"]
    for method in checks:
        bench.require_resistor(dict(method=method))


@pytest.mark.parametrize("method", [*bench.LIMITS, None, {}, [], "FAKE", "OCPT", "ECN"])
def test_desktop_rejects_unverified_internal_even_with_a_confirmed_port(monkeypatch, method):
    monkeypatch.delenv("VOLTLAB_STATION", raising=False)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    check = Mock(side_effect=AssertionError("unexpected plan resolution"))
    monkeypatch.setattr(capture.dummy, "resolve", check)
    settings = dict(method=method, up=True, rde_disconnected=True)
    payload = dict(port="COM8", confirmed=True, interval=0.5, points=12, internal=settings, options={})
    api = Api()
    try:
        result = api.call("instrumentStart", payload)
        assert not result["ok"] and not api._session
        if type(method) is str and method in bench.LIMITS:
            assert bench.LIMITS[method]["title"] in result["error"]
        check.assert_not_called()
    finally:
        api._shutdown()
