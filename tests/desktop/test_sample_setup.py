"""Native Windows session approval stays independent of projects and JS values."""

from types import SimpleNamespace

import pytest

from tests.desktop.test_sample_route import call, design
from voltlab.acquisition.sample_route import LocalBinding
from voltlab.desktop import sample_setup as setup
from voltlab.desktop.app import Api


def selection():
    return setup.profile(("COM8", "unit"), "合成测试", "-0.4", "0.6", "1", "50")


@pytest.fixture
def desktop(monkeypatch):
    import serial

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected serial access")

    monkeypatch.setattr(serial, "Serial", forbidden)
    device = SimpleNamespace(device="COM8", serial_number="unit", vid=0x10C4, pid=0xEA60)
    monkeypatch.setattr(setup.list_ports, "comports", lambda: [device])
    monkeypatch.setattr(setup.device_gate, "blocked", lambda p: False)
    monkeypatch.setattr(setup, "prompt", lambda *args: selection())
    api = Api()
    api._window = SimpleNamespace(native=object())
    yield api
    api._shutdown()


def test_setup_scoped_and_offer_invalidated(desktop, monkeypatch):
    a = desktop
    assert not a.call("sampleConnection", {"confirmed": True})["ok"]
    assert not a._capture.sample_binding
    assert call(a, "sampleConnection", {}) is True
    assert type(a._capture.sample_binding) is LocalBinding
    offer = call(a, "instrumentPlanReview", dict(row=design(), scope="sample"))
    assert offer["program"]["sampleEnvelope"]["maxCurrentA"] == 0.001
    assert call(a, "sampleConnection", {}) is True
    assert not a.call(
        "instrumentPlanStart",
        dict(token=offer["token"], port="COM8", scope="sample", paper={}, confirmed=True),
    )["ok"]
    old = a._capture.sample_binding
    monkeypatch.setattr(setup, "prompt", lambda *args: None)
    assert call(a, "sampleConnection", {}) is False and a._capture.sample_binding is old
    a._history_of = object()
    assert not a.call("sampleConnection", {})["ok"]


def test_no_change_to_registered_profile_or_occupied_session(desktop):
    desktop._capture.pending = True
    assert not desktop.call("sampleConnection", {})["ok"]
    desktop._capture.pending = False
    registered = LocalBinding(selection())
    desktop._capture.sample_binding = registered
    assert not desktop.call("sampleConnection", {})["ok"]
    assert desktop._capture.sample_binding is registered


def test_ambiguous_stale_and_blocked_port(desktop, monkeypatch):
    item = setup.list_ports.comports()[0]
    monkeypatch.setattr(setup.list_ports, "comports", lambda: [item, item])
    assert not desktop.call("sampleConnection", {})["ok"]
    monkeypatch.setattr(setup.list_ports, "comports", lambda: [item])
    monkeypatch.setattr(setup.device_gate, "blocked", lambda p: True)
    assert not desktop.call("sampleConnection", {})["ok"]
    monkeypatch.setattr(setup.device_gate, "blocked", lambda p: False)

    def replace(*args):
        item.serial_number = "other"
        return selection()

    monkeypatch.setattr(setup, "prompt", replace)
    assert not desktop.call("sampleConnection", {})["ok"]
    assert desktop._capture.sample_binding is None


@pytest.mark.parametrize(
    "field,value", [(0, -11), (1, 11), (2, 0), (2, 251), (2, "nan"), (3, 0), (3, 101)]
)
def test_range(field, value):
    values = [-10, 10, 250, 100]
    values[field] = value
    with pytest.raises(ValueError):
        setup.profile(("COM8", "unit"), "synthetic", *values)
