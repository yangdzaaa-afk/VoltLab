"""Exercise the packaged local path without a serial port or an SSH client."""

import hashlib
import json
from threading import Event

import pytest

from voltlab.__main__ import main
from voltlab.acquisition import device_gate, ocpt_run, station
from voltlab.acquisition.decoders.adc import Channel
from voltlab.desktop import local_bench
from voltlab.desktop.controllers import bench_methods, capture
from voltlab.workflow import sessions

PORT = "COM3"


@pytest.fixture
def simulated(monkeypatch, tmp_path):
    data = dict(calls=[], mark=Event())

    def forbidden(*_args, **_kwargs):
        pytest.fail("The local suite must not use an SSH profile or open real USB.")

    monkeypatch.setattr(station, "configured", forbidden)
    monkeypatch.setattr(ocpt_run, "isolated", forbidden)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(device_gate, "blocked", lambda _: False)
    monkeypatch.setattr(capture, "candidates", lambda: [PORT])
    pin = capture._start_record

    def record(api, stream):
        old = stream.change

        def notify(*args, **kwargs):
            marked = old(*args, **kwargs)
            data["mark"].set()
            return marked

        stream.change = notify
        return pin(api, stream)

    monkeypatch.setattr(capture, "_start_record", record)

    def driver(port, *, interval, points, confirmed, trace, ready, received, cancel):
        data["calls"].append(port)
        assert (port, interval, points, confirmed) == (PORT, 0.05, 120, True)
        trace.update(firmware=dict(version="22.02"), opened=True, closed=False, exit_sequence="pending")
        if data.get("fail") == "first":
            trace.update(closed=True)
            raise OSError("串口未确认退出")
        timing = ocpt_run.plan(interval, points)
        divider = timing.low + 65536 * timing.high
        spec = Channel("OCPT", timing.mode, points, 10.0, 0.0, 1.0, 9.8, timing.interval, divider=divider)
        ready(spec)
        for i in range(points):
            if cancel():
                break
            received(((32768 + i) * divider).to_bytes(timing.mode, "little"), (i + 1) * interval)
            if i == 4:
                if data.get("fail") == "partial":
                    trace.update(closed=True)
                    raise OSError("收数中断")
                assert data["mark"].wait(5)
                if data.get("stop"):
                    for _ in range(1000):
                        if cancel():
                            break
                        Event().wait(0.005)
                    else:
                        pytest.fail("The desktop failed to request stop.")
        trace.update(
            closed=True,
            exit_sequence="sent",
            series=dict(state="cancelled" if cancel() else "complete"),
        )

    monkeypatch.setattr(ocpt_run, "acquire", driver)
    return data


def _argv(log):
    return ["--local-bench", "--port", PORT, "--log", str(log)]


def _events(log):
    return [json.loads(s) for s in log.read_text("utf-8").splitlines()]


def test_local_bench_inventory_covers_every_detached_method():
    assert len(local_bench.METHODS) == len(set(local_bench.METHODS)) == 25
    assert set(local_bench.METHODS) == set((*bench_methods.INPUTS, *bench_methods.RESISTOR))
    assert all(local_bench._plan(method)["points"] >= 5 for method in local_bench.METHODS)
    assert local_bench._plan("IMP")["points"] == 60
    assert local_bench._plan("FTACV")["points"] == 8192
    settings = local_bench._plan("STEP")["internal"]
    settings["levels"][0] = 1000
    assert local_bench._plan("STEP")["internal"]["levels"][0] == 0


@pytest.mark.parametrize("stop", [True, False])
def test_direct_path_live_mark_port_close_and_reopen(simulated, tmp_path, stop):
    log = tmp_path / "local.jsonl"
    simulated["stop"] = stop
    argv = [*_argv(log), "--method", "OCPT", "--isolated", *(["--stop"] if stop else [])]
    assert main(argv) == 0, _events(log)
    start, case, result, end = _events(log)
    assert [r["event"] for r in (start, case, result, end)] == ["start", "case", "verified", "finished"]
    assert start["connection"] == "local-usb" and case["plan"]["points"] == 120
    assert result["status"] == ("stopped" if stop else "complete")
    assert result["counts"] == [5 if stop else 120]
    assert result["closed"] and result["exit_sent"] and result["mark_points"] == 5
    assert result["live_frames"] and result["preview_channels"] == 1
    record = tmp_path / result["file"]
    assert result["sha256"] == hashlib.sha256(record.read_bytes()).hexdigest()
    assert main(argv) == 1 and simulated["calls"] == [PORT]


@pytest.mark.parametrize("phase", ["first", "partial"])
def test_suite_stops_and_preserves_failure(simulated, tmp_path, phase):
    simulated["fail"] = phase
    log = tmp_path / "suite.jsonl"
    assert main([*_argv(log), "--suite", "--isolated"]) == 1
    start, case, failed = _events(log)
    assert start["cases"] == 25
    assert case["method"] == failed["method"] == "OCPT"
    assert failed["event"] == "failure" and failed["exit_sequence"] == "pending" and failed["closed"]
    assert simulated["calls"] == [PORT]
    if phase == "partial":
        assert failed["points"] == 5 and not failed["diagnostic"]
        assert sessions.load(tmp_path / failed["file"])[2] == "stopped"
    else:
        assert not failed["file"] and failed["points"] == 0
        assert (tmp_path / "诊断" / failed["diagnostic"]).is_file()


def test_connection_flags_and_blocked_port_never_start(simulated, tmp_path, monkeypatch):
    log = tmp_path / "never.jsonl"
    with pytest.raises(SystemExit) as e:
        main([*_argv(log), "--suite"])
    assert e.value.code == 2
    assert main([*_argv(log), "--isolated", "--suite", "--stop"]) == 2
    assert not log.exists()
    monkeypatch.setattr(device_gate, "blocked", lambda _: True)
    assert main([*_argv(log), "--isolated", "--suite"]) == 1
    assert _events(log)[-1]["reason"] == device_gate.BLOCKED
    assert not simulated["calls"]
