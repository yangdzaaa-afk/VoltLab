import json

from voltlab.__main__ import main
from voltlab.acquisition import station
from voltlab.desktop import readiness


def test_local_report_never_opens_usb_or_reads_ssh(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError("Installation checks must not start serial I/O or SSH")

    home = tmp_path / "Sessions"
    monkeypatch.setattr(readiness.sessions, "home", lambda: home)
    monkeypatch.setattr(readiness, "edge_runtime", lambda: "140.0.3485.66")
    monkeypatch.setattr(readiness.device_gate, "blocked", lambda p: p == "COM3")
    monkeypatch.setattr(readiness.link660, "candidates", lambda: ["COM3", "COM8"])
    monkeypatch.setattr(readiness.link660, "require_idle", lambda: None)
    monkeypatch.setattr(readiness.link660.serial, "Serial", forbidden)
    monkeypatch.setattr(station, "configured", forbidden)
    report = tmp_path / "ready.json"
    args = ["--check-local", str(report)]
    assert main(args) == 0
    first = report.read_bytes()
    data = json.loads(first)
    assert data["storage_ready"] and not list(home.iterdir())
    assert not data["device_opened"] and data["connection"] == "local-usb"
    assert data["ports"] == [{"port": "COM3", "blocked": True}, {"port": "COM8", "blocked": False}]
    assert main(args) == 1 and report.read_bytes() == first
    assert main(["--check-local", "relative.json"]) == 2


def test_missing_components_are_reported_without_hardware_assumptions(monkeypatch, tmp_path):
    bad_home = tmp_path / "not-a-folder"
    bad_home.touch()
    monkeypatch.setattr(readiness.sessions, "home", lambda: bad_home)
    monkeypatch.setattr(readiness, "edge_runtime", lambda: None)
    monkeypatch.setattr(readiness.link660, "candidates", lambda: [])
    monkeypatch.setattr(readiness.link660, "require_idle", lambda: None)
    report = tmp_path / "missing.json"
    assert main(["--check-local", str(report)]) == 1
    data = json.loads(report.read_bytes())
    assert not data["storage_ready"] and data["webview2"] is None and data["ports"] == []
    assert set(data["issues"]) == {"webview2", "storage"}
