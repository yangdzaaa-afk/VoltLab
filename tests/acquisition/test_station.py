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
        "IPAD",
        "FTACV",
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
    if method == "FTACV":
        choice = dict(method=method, width=15, up=False, frequency=2, period_points=256, segments=2)
    if method == "IPAD":
        choice = dict(
            method="IPAD",
            levels=[0, 5, -2, 1, 10, -10],
            durations_ms=[50, 150, 150, 50, 50, 50],
            cycles=5,
        )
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
    if method == "FTACV":
        assert cmd[cmd.index("--ft") + 1 : cmd.index("--stream")] == "2 256 2 -15".split()
        assert float(cmd[cmd.index("--interval") + 1]) == 1 / 512
        return
    if method == "IPAD":
        assert (
            cmd[cmd.index("--ipad") + 1 : cmd.index("--stream")]
            == "5 0 50 5 150 -2 150 1 50 10 50 -10 50".split()
        )
        assert "--direction" not in cmd
        return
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


@pytest.mark.parametrize(
    "change",
    [
        None,
        "failed",
        "raw",
        "length",
        "passed",
        "firmware",
        "firmware_repeat",
        "exit",
        "closed",
        "range",
        "weight",
        "coefficient",
        "zero",
        "timeout",
        "short",
    ],
)
def test_verify_remote_offset_data(config, monkeypatch, change):
    from voltlab.acquisition.checks.offsets import summarize

    profile = station.Station(**config)
    fw = dict(version="22.02", revision="2022-10-11")
    counts = [32768 * 50000] * 7
    if change == "failed":
        counts[5] += int(0.011 * 32768 / 10 * 50000)
    result = summarize(counts, dict(channel=1, span=10.0, zero=0.0, gain=1.0))
    packet = dict(
        version=__version__,
        port=profile.port,
        closed=True,
        exit_sequence="sent",
        ok=True,
        firmware=dict(fw, ms=3.2, received=26),
        offset_firmware=fw,
        offsets=result,
    )
    row = result["readings"][0]
    if change == "raw":
        row["raw"] += 2000
    if change == "length":
        result["readings"].pop()
    if change == "passed":
        result["passed"] = 1
    if change == "firmware":
        packet["firmware"]["version"] = "22.03"
    if change == "firmware_repeat":
        fw["version"] = "22.03"
    if change == "exit":
        packet["exit_sequence"] = "pending"
    if change == "closed":
        packet["closed"] = False
    if change == "range":
        row["range"] = True
    if change == "weight":
        row["offset_V"] = 0.00011
    if change == "coefficient":
        result["coefficient"]["gain"] = 0.7
    if change == "zero":
        result["coefficient"]["zero"] = True
    if change == "timeout":
        packet.update(ok=False, error="读取超时")
    value = json.dumps(packet).encode()
    if change == "short":
        value = value[:40]
    proc = Mock(side_effect=[ok(), ok(), ok(), subprocess.CompletedProcess([], 0, value), ok()])
    monkeypatch.setattr(station.subprocess, "run", proc)
    trace = {}
    if change in (None, "failed"):
        info = profile.check_offsets("COM8", confirmed=True, trace=trace)
        assert info == result and info["passed"] == (change is None)
        assert trace["closed"] and trace["exit_sequence"] == "sent"
    else:
        with pytest.raises((ValueError, IOError)):
            profile.check_offsets("COM8", confirmed=True, trace=trace)
        assert "offsets" not in trace
    assert proc.call_args_list[3].args[0][-1] == "--offsets"
    assert "Remove-Item -LiteralPath" in proc.call_args_list[4].args[0][-1]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "firmware",
        "echo",
        "checksum",
        "baud",
        "valid",
        "closed",
        "port",
        "factor",
        "json",
        "missing",
        "timeout",
    ],
)
def test_two_read_inspection_validates_fields_and_releases_helper(config, monkeypatch, bad):
    from struct import pack

    from voltlab.acquisition.calibration import converter_fields

    profile = station.Station(**config)
    common = dict(version=__version__, port=profile.port, baud=115200, closed=True, ok=True)
    echo = [dict(tx=s, rx=s) for s in ("55", "AA")]
    first = dict(common, frames=echo, firmware=dict(version="22.02", revision="2022-10-11", received=26))
    center = 32768 * 50000
    raw = pack(
        "<18I",
        *(
            [center] * 4
            + [round(center * r) for r in (1.9, 1.96, 1.9, 1.96)]
            + [32768, 48768]
            + [center] * 8
        ),
    )
    record = converter_fields(raw[:4], raw)
    second = dict(common, frames=echo * 2, adc=record)
    if bad == "firmware":
        first["firmware"]["version"] = "22.03"
    if bad == "echo":
        first["frames"][1]["rx"] = "55"
    if bad == "checksum":
        second["version"] = "previous"
    if bad == "baud":
        second["baud"] = 19200
    if bad == "valid":
        record["dac"][0]["valid"] = True
    if bad == "closed":
        second["closed"] = False
    if bad == "port":
        second["port"] = "COM6"
    if bad == "factor":
        record["charge"]["factor"] *= -1
    if bad == "missing":
        record["words"].pop()
    results = [ok(), ok(), ok(), subprocess.CompletedProcess([], 0, json.dumps(first).encode())]
    if bad not in ("firmware", "echo"):
        payload = json.dumps(second).encode() if bad != "json" else b"?"
        results.append(subprocess.CompletedProcess([], int(bad == "timeout"), payload))
    proc = Mock(side_effect=[*results, ok()])
    monkeypatch.setattr(station.subprocess, "run", proc)
    if bad:
        with pytest.raises((ValueError, IOError)):
            profile.inspect_calibration("COM8", confirmed=True)
    else:
        info = profile.inspect_calibration("COM8", confirmed=True)
        assert info["comparison"]["status"] == "polarity" and info["converters"] == record
        assert info["closed"] and info["firmware"] == "22.02"
    assert proc.call_args_list[3].args[0][-1] == "--firmware"
    if bad not in ("firmware", "echo"):
        assert proc.call_args_list[4].args[0][-1] == "--adc"
    assert "Remove-Item -LiteralPath" in proc.call_args_list[-1].args[0][-1]


@pytest.mark.parametrize(
    "change",
    [
        None,
        "offset",
        "clip",
        "deviation",
        "raw",
        "status",
        "valid",
        "factor",
        "extra",
        "missing",
        "truncated",
        "word",
        "size",
        "early",
        "baud",
        "state",
        "level",
        "exit",
        "bool",
    ],
)
def test_station_recomputes_sensitivity_and_checks_cleanup(config, monkeypatch, change):
    from tools.check_desktop import simulated_sensitivity

    report = dict(version=__version__, port="COM8", baud=115200, ok=True)
    simulated_sensitivity("COM8", confirmed=True, trace=report, case=change)
    result = report["sensitivity"]
    if change == "raw":
        result["samples"][0]["raw"] += 1000
    if change == "status":
        result["passed"] = False
    if change == "valid":
        report["converters"]["dac"][1]["valid"] = False
    if change == "factor":
        result["result"]["factor"] += 0.001
    if change == "extra":
        report["steps"].insert(-5, dict(slot=2, complete=True))
    if change == "missing":
        report["steps"].pop(-6)
    if change == "truncated":
        report["steps"][-1]["complete"] = False
    if change == "word":
        result["samples"][1]["code"] += 1
    if change == "size":
        report["steps"][-8]["bytes"] = 3
    if change == "early":
        result["samples"].pop()
    if change == "baud":
        report["baud"] = 19200
    if change == "state":
        result["state"] = "clipped"
    if change == "level":
        result["samples"][1]["target_mV"] = -10
    if change == "exit":
        report["exit_sequence"] = "pending"
    if change == "bool":
        result["passed"] = 1
    proc = Mock(
        side_effect=[
            ok(),
            ok(),
            ok(),
            subprocess.CompletedProcess([], 0, json.dumps(report).encode()),
            ok(),
        ]
    )
    monkeypatch.setattr(station.subprocess, "run", proc)
    profile = station.Station(**config)
    trace = {}
    if change in (None, "offset", "clip", "deviation"):
        assert (
            profile.check_offsets("COM8", confirmed=True, trace=trace, low_pair=True) == report["offsets"]
        )
        assert trace["sensitivity"] == result and result["passed"] == (change is None)
    else:
        with pytest.raises(ValueError):
            profile.check_offsets("COM8", confirmed=True, trace=trace, low_pair=True)
        assert "sensitivity" not in trace
    assert proc.call_args_list[3].args[0][-1] == "--sensitivity"
    assert "Remove-Item -LiteralPath" in proc.call_args_list[4].args[0][-1]


@pytest.mark.parametrize(
    "stdout,stderr,reason",
    [
        (b"", b"ssh: connect to host 192.0.2.4 port 22: Connection timed out", "连接超时"),
        (b"", b"Connection refused", "拒绝连接"),
        (b"", b"bind 192.0.2.3: Can't assign requested address", "有线网卡"),
        (b"", b"Permission denied (publickey)", "身份验证"),
        (b"", b"Host key verification failed.", "身份核验失败"),
        (b"", b"WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!", "身份已变化"),
        (b"", b"No route to host", "校园网"),
        (b"", b"network is unreachable", "校园网"),
        (b"", b"untrusted server text", "连接或校验未通过"),
        (b"CAPTURE", b"", "已有 VoltLab 采集进程"),
        (b"BUSY", b"", "辰华软件"),
        (b"PORT", b"", "CP210x"),
    ],
)
def test_probe_reports_only_an_actionable_reason(config, monkeypatch, stdout, stderr, reason):
    remote = station.Station(**config)
    child = Mock(
        return_value=subprocess.CompletedProcess(
            [], 1 if stdout else 255, stdout, stderr + b" secret user@192.0.2.4"
        )
    )
    monkeypatch.setattr(station.subprocess, "run", child)
    with pytest.raises(OSError, match=reason) as error:
        remote.check()
    assert "192.0." not in str(error.value) and "secret" not in str(error.value)
    child.assert_called_once()
    body = child.call_args.args[0][-1]
    assert "VoltLab-*" in body and "SerialPort" not in body and "Remove-Item" not in body


def test_remote_current_only_requires_an_exclusive_request(config, monkeypatch):
    remote = station.Station(**config)
    run = Mock(return_value=ok())
    monkeypatch.setattr(station.subprocess, "run", run)
    from unittest.mock import MagicMock

    proc = MagicMock()
    monkeypatch.setattr(station.subprocess, "Popen", proc)
    sink = Mock()
    monkeypatch.setattr(station.remote_stream, "receive", sink)
    opts = dict(
        confirmed=True,
        trace={},
        points=40,
        interval=0.25,
        ready=Mock(),
        received=Mock(),
        cancel=lambda: False,
        noise_current=True,
    )
    for override in (dict(internal=dict(method="i-t", mv=5)), dict(points=41), dict(noise_current=1)):
        with pytest.raises(ValueError):
            remote.acquire("COM8", **(opts | override))
    run.assert_not_called()
    proc.assert_not_called()
    remote.acquire("COM8", **opts)
    cmd = proc.call_args.args[0]
    assert {"--ecn-current", "--stream", "--isolated"} <= set(cmd)
    assert not {"--internal", "--ocpt", "--millivolts"}.intersection(cmd)
    assert cmd[cmd.index("--interval") + 1] == "0.25" and cmd[cmd.index("--points") + 1] == "40"
    assert sink.call_args.kwargs["noise_current"] is True


@pytest.mark.parametrize(
    "internal",
    [
        dict(method="CA", start_mv=0, first_mv=10, second_mv=-6, hold_ms=500, sample_ms=5, segments=2),
        dict(method="CC", start_mv=-5, first_mv=15, second_mv=-5, hold_ms=500, sample_ms=5, segments=2),
        dict(method="STEP", start_mv=0, levels=[5, 0], durations_ms=[30, 60], cycles=2, sample_ms=15),
        dict(
            method="ACV", start_mv=-10, end_mv=9, step_mv=2, frequency=50, period_ms=200, amplitude_mv=3
        ),
        dict(
            method="SHACV", start_mv=10, end_mv=-9, step_mv=2, frequency=50, period_ms=200, amplitude_mv=3
        ),
    ],
)
def test_remote_helper_cannot_drop_variable_parameters(config, monkeypatch, internal):
    from voltlab.acquisition import dummy

    p = dummy.resolve(internal)
    remote = station.Station(**config)
    monkeypatch.setattr(station.Station, "_worker", lambda *args: pytest.fail("unexpected worker"))
    with pytest.raises(ValueError, match="本机 USB"):
        remote.acquire(
            "COM3",
            confirmed=True,
            interval=p.interval,
            points=p.count,
            internal=internal,
            trace={},
            ready=None,
            received=None,
            cancel=lambda: False,
        )
