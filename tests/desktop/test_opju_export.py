"""Native export's actual bridge, source gating, and failure-safe output."""

import hashlib
import threading

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.reporting.origin import runtime, transfer
from voltlab.workflow import sessions


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "Sessions")
    name = TraceName("synthetic")
    name.technique = "LSV"
    api = Api()
    api._add([(name, ("E", np.array([0.1, 0.2, 0.3]), np.array([1e-3, 2e-3, 3e-3]), None))])
    return api


def profile(api):
    return api.call("readExportPreferences", {})["value"]


def request():
    return {"ids": [0], "o": {"mode": "raw", "basis": "original", "paper": {}}}


def test_gating(api, monkeypatch):
    monkeypatch.setattr(runtime.standalone_route, "_backend", lambda: None)
    monkeypatch.setattr(runtime, "unavailable", lambda: "no Orglab")
    assert "opju" not in profile(api)["available"]
    assert profile(api)["unavailable"]["opju"] == "no Orglab"
    assert not api.call("opju", request())["ok"]
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    assert profile(api)["available"][0] == "opju"
    assert profile(api)["notes"]
    assert hashlib.sha256(transfer.TEMPLATE.read_bytes()).hexdigest() == transfer.TEMPLATE_HASH


def test_export_cancel_does_not_call_worker(api, monkeypatch):
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    monkeypatch.setattr(dialogs, "select_destination", lambda _: None)
    monkeypatch.setattr(runtime, "encode", lambda _spec: pytest.fail("worker called on cancel"))
    assert api.call("opju", request()) == {"ok": True, "value": "已取消"}


def test_export_worker_failure_and_collision_preserve_path(api, monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    target = tmp_path / "synthetic.opju"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)

    def fail(_):
        raise ValueError("simulated worker failure")

    monkeypatch.setattr(runtime, "encode", fail)
    assert not api.call("opju", request())["ok"]
    assert not target.exists()
    target.write_bytes(b"existing")
    assert not api.call("opju", request())["ok"]
    assert target.read_bytes() == b"existing"
    assert not list(tmp_path.glob(".voltlab-opju-*"))


def test_export_releases_global_lock_and_preserves_selected_view(api, monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    target = tmp_path / "synthetic.opju"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    started, release = threading.Event(), threading.Event()
    verified = []

    def encode(spec):
        from voltlab.reporting.origin import sheets

        tables = sheets.sheets(spec)
        assert {"Plot", "Raw", "Results", "Record", "Fit", "View", "Style", "Text"} <= set(tables)
        verified.append(spec["native"]["x"]["limits"])
        started.set()
        assert release.wait(10)
        return b"test-only-worker-byte-result"

    monkeypatch.setattr(runtime, "encode", encode)
    result = []
    p = request()
    p["o"]["paper"] = {"xmin": 0.12, "xmax": 0.28}
    thread = threading.Thread(target=lambda: result.append(api.call("opju", p)))
    thread.start()
    try:
        assert started.wait(10)
        # Another bridge action can read preferences while the worker is blocked.
        assert profile(Api())["available"][0] == "opju"
    finally:
        release.set()
        thread.join(10)
    assert result[0]["ok"], result
    assert target.read_bytes() == b"test-only-worker-byte-result"
    assert np.allclose(verified[0], [0.12, 0.28])
    assert not list(tmp_path.glob(".voltlab-opju-*"))
    assert np.array_equal(api._items[0][1][1], [0.1, 0.2, 0.3])


@pytest.mark.parametrize(
    "payload", [{"ids": [-1], "o": {}}, {"ids": [0, 0], "o": {}}, {"ids": [0], "o": {"limit": 10}}]
)
def test_rejects_bad_selection(api, monkeypatch, payload):
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    monkeypatch.setattr(dialogs, "select_destination", lambda _: pytest.fail("invalid selection"))
    assert not api.call("opju", payload)["ok"]
