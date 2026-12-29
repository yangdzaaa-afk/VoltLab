"""Station profiles, transfer checks and cleanup. Uses fake SSH processes only."""

import hashlib
import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from voltlab import __version__
from voltlab.__main__ import main
from voltlab.acquisition import station
from voltlab.acquisition.spot import reading


@pytest.fixture
def config(tmp_path, monkeypatch):
    key = tmp_path / "local-key"
    pin = tmp_path / "known hosts"
    exe = tmp_path / f"VoltLab-LinkCheck-{__version__}.exe"
    key.write_text("example")
    pin.write_text("192.0.2.4 ssh-ed25519 placeholder")
    exe.write_bytes(b"helper")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.delenv("VOLTLAB_STATION", raising=False)
    return dict(
        host="192.0.2.4",
        client="192.0.2.5",
        port="COM8",
        user="Lab",
        identity=str(key),
        known_hosts=str(pin),
        helper=str(exe),
        sha256=hashlib.sha256(b"helper").hexdigest(),
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"user": "A&x"},
        {"user": "-p"},
        {"port": "COM3&"},
        {"port": "COM00"},
        {"client": "192.0.2.4"},
        {"host": "-oFake=yes"},
        {"host": "192.0.2.99"},
        {"host": "127.0.0.1"},
        {"identity": "relative.key"},
        {"sha256": "1234"},
    ],
)
def test_local_profile_validation(config, bad):
    with pytest.raises(ValueError):
        station.Station(**dict(config, **bad))


def ok():
    return subprocess.CompletedProcess([], 0, b"OK", b"")


def test_profile_and_port_only_check(config, monkeypatch, tmp_path):
    child = Mock(return_value=ok())
    monkeypatch.setattr(station.subprocess, "run", child)
    assert station.configured() is None and main(["--check-station"]) == 2
    path = tmp_path / "station.json"
    path.write_text(json.dumps(dict(profile="voltlab-usb-v1", **config)))
    monkeypatch.setenv("VOLTLAB_STATION", str(path))
    assert main(["--check-station"]) == 0
    command = child.call_args.args[0]
    assert "StrictHostKeyChecking=yes" in command and "PasswordAuthentication=no" in command
    assert "ClearAllForwardings=yes" in command and "IdentityAgent=none" in command
    assert command[-2] == "Lab@192.0.2.4"
    assert "Get-CimInstance" in command[-1] and "Remove-Item" not in command[-1]
    path.write_text("{}")
    assert main(["--check-station"]) == 1
    child.assert_called_once()


def test_explicit_confirmation_and_file_identity(config, monkeypatch):
    remote = station.Station(**config)
    child = Mock()
    monkeypatch.setattr(station.subprocess, "run", child)
    for port, confirm in (("COM8", 1), ("COM8", False), ("COM9", True)):
        with pytest.raises(ValueError):
            remote.spot(port, confirmed=confirm, trace={})
    Path(config["helper"]).write_bytes(b"changed")
    with pytest.raises(ValueError):
        remote.spot("COM8", confirmed=True, trace={})
    child.assert_not_called()


def test_one_shot_and_cleanup(config, monkeypatch):
    remote = station.Station(**config)
    result = reading(
        (32768 * 50000).to_bytes(4, "little"), dict(channel=1, span=10.0, zero=0.001, gain=1)
    )
    reply = dict(
        ok=True,
        version=__version__,
        port=remote.port,
        closed=True,
        exit_sequence="sent",
        spot=dict(result, isolated=True),
        firmware=dict(version="22.02", revision="2022-10-11"),
    )
    child = Mock(
        side_effect=[
            ok(),
            ok(),
            ok(),
            subprocess.CompletedProcess([], 0, json.dumps(reply).encode()),
            ok(),
        ]
    )
    monkeypatch.setattr(station.subprocess, "run", child)
    assert remote.spot("COM8", confirmed=True, trace={}) == result
    before, transfer, verify, action, cleanup = child.call_args_list
    assert "Test-Path" in before.args[0][-1]
    assert "sftp.exe" in transfer.args[0][0]
    remote_file = action.args[0][-7]
    assert remote_file.encode() in transfer.kwargs["input"]
    assert "Get-FileHash" in verify.args[0][-1]
    command = cleanup.args[0][-1]
    assert remote_file in command and "Remove-Item -LiteralPath" in command
    assert config["sha256"] in command and "Recurse" not in command


@pytest.mark.parametrize("where", ["pre", "upload", "verify", "action", "cleanup"])
def test_failures(config, monkeypatch, where):
    remote = station.Station(**config)
    stages = ["pre", "upload", "verify", "action", "cleanup"]
    calls = []

    def fake(args, **kw):
        step = "cleanup" if "Remove-Item" in args[-1] else stages[len(calls)]
        calls.append(step)
        if step == where:
            raise subprocess.TimeoutExpired("ssh", 5)
        return ok()

    monkeypatch.setattr(station.subprocess, "run", fake)
    with pytest.raises((OSError, ValueError)) as caught:
        remote.spot("COM8", confirmed=True, trace={})
    assert calls[-1] == ("pre" if where == "pre" else "cleanup")
    if where == "cleanup":
        assert "未确认清理" in str(caught.value)
    if where in ("pre", "upload", "verify"):
        assert "action" not in calls


@pytest.mark.parametrize(
    "method",
    [
        "i-t",
        "CV",
        "LSV",
        "TAFEL",
        "SCV",
        "CA",
        "CC",
        "DPV",
        "NPV",
        "DNPV",
        "SWV",
        "DPA",
        "DDPA",
        "TPA",
        "STEP",
    ],
)
def test_internal_station_command(config, monkeypatch, method):
    from unittest.mock import MagicMock

    remote = station.Station(**config)
    mock = Mock(return_value=ok())
    monkeypatch.setattr(station.subprocess, "run", mock)
    proc = MagicMock()
    monkeypatch.setattr(station.subprocess, "Popen", proc)
    sink = Mock()
    monkeypatch.setattr(station.remote_stream, "receive", sink)
    choice = (
        dict(method=method, mv=-5)
        if method == "i-t"
        else dict(method=method, width=20, rate=20, up=False)
    )
    if method in station.dummy.STEPS:
        choice = dict(method=method, width=20, hold_ms=2000, segments=2, up=False)
    if method in station.dummy.pulses.PERIODS:
        choice = dict(method=method, width=15, period_ms=200, up=False)
    if method in station.dummy.amperometric.MEASURED:
        choice = dict(method=method, width=10, phase_ms=100, cycles=20, up=False)
    if method == "STEP":
        choice = dict(
            method="STEP", levels=[5, -5, 0], durations_ms=[100, 150, 50], sample_ms=50, cycles=2
        )
    plan = station.dummy.resolve(choice, *((0.05, 30) if method == "i-t" else (None, None)))
    opts = dict(
        confirmed=True,
        trace={},
        points=plan.count,
        interval=plan.interval,
        ready=Mock(),
        received=Mock(),
        cancel=lambda: False,
    )
    with pytest.raises(ValueError):
        remote.acquire("COM8", internal=dict(choice, method="CV --ocp"), **opts)
    mock.assert_not_called()
    remote.acquire("COM8", internal=choice, **opts)
    cmd = proc.call_args.args[0]
    assert cmd[cmd.index("--internal") + 1] == method and "--ocpt" not in cmd and "--stream" in cmd
    assert sink.call_args.kwargs["internal"] == choice
    if method == "STEP":
        assert cmd[cmd.index("--steps") + 1 : cmd.index("--stream")] == "50 2 5 100 -5 150 0 50".split()
        assert "--direction" not in cmd
        return
    if method == "i-t":
        assert cmd[cmd.index("--millivolts") + 1] == "-5"
    else:
        assert cmd[cmd.index("--direction") + 1] == "down"
        assert cmd[cmd.index("--width") + 1] == str(choice["width"])
        if method in station.dummy.amperometric.MEASURED:
            assert cmd[cmd.index("--phase-ms") + 1] == "100" and cmd[cmd.index("--points") + 1] == "20"
            assert "--period-ms" not in cmd and "--rate" not in cmd
            return
        if method in station.dummy.pulses.PERIODS:
            assert cmd[cmd.index("--period-ms") + 1] == "200"
            assert "--rate" not in cmd and "--hold-ms" not in cmd
            return
        if method in station.dummy.STEPS:
            assert cmd[cmd.index("--hold-ms") + 1] == "2000" and cmd[cmd.index("--segments") + 1] == "2"
            assert "--rate" not in cmd
        else:
            assert cmd[cmd.index("--rate") + 1] == "20"
