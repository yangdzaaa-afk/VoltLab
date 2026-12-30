"""Offline integration of local WE1 capture, its durable record and export."""

import csv
import io
import threading
from copy import deepcopy
from time import monotonic, sleep

import pytest
from PIL import Image

from tests.fixtures.we1 import saved_driver, simulate, synthetic
from voltlab.acquisition import station, we1_check
from voltlab.acquisition.we1_record import verify
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.workflow import sessions, we1_data

PORT = "COM3"
PAYLOAD = dict(target="local", port=PORT, we1Connected=True, method="CP", options={})


def call(api, cmd, p=None):
    reply = api.call(cmd, p)
    assert reply["ok"], reply
    return reply["value"]


def wait_for_frame(api):
    until = monotonic() + 3
    while True:
        info = call(api, "poll")
        if info.get("frame"):
            return info
        assert info["state"] == "running" and monotonic() < until, info
        sleep(0.01)


@pytest.fixture
def api(tmp_path, monkeypatch):
    def forbidden(*a, **p):
        pytest.fail("Local path must not require SSH or access real hardware")

    monkeypatch.setattr(station, "configured", forbidden)
    monkeypatch.setattr(we1_check, "isolated", forbidden)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: [PORT])
    result = Api()
    yield result
    result._shutdown()


@pytest.mark.parametrize("method", we1_check.METHODS)
@pytest.mark.parametrize("reverse", [False, True])
def test_local_api_complete_and_reopen(api, tmp_path, monkeypatch, method, reverse):
    trace = synthetic(simulate(monkeypatch), method, reverse)
    monkeypatch.setattr(we1_check, "acquire", saved_driver(trace))
    start = call(
        api,
        "instrumentWe1Start",
        dict(PAYLOAD, method=method, reverse=reverse, rdeDisconnected=method == "HMV"),
    )
    api._session.thread.join(4)
    final = call(api, "poll")
    assert final["state"] == "complete" and final["frame"], final
    assert final["capture"]["closed"] and final["capture"]["exitSent"]
    actual, settings, state = sessions.load(tmp_path / start["record"])
    expected = verify(trace)
    assert state == "complete" and settings["capture"]["origin"] == we1_data.LIVE
    assert settings["basis"] == "original" and "ref" not in settings
    assert actual[0][0].metadata["WE1 原始记录"] == trace
    assert actual[0][1][2].tolist() == [r.value for r in expected.samples]
    assert actual[0][0].source["主机收到时间 / s"].tolist() == [r.arrival for r in expected.samples]
    ids = final["library"]["ids"]
    assert len(ids) == 1
    exported = {}

    def save(name, data):
        exported[name] = data
        return name

    monkeypatch.setattr(dialogs, "save_as", save)
    call(api, "csv", dict(ids=ids, o=settings))
    call(api, "png", dict(ids=ids, o=deepcopy(settings)))
    with Image.open(io.BytesIO(exported["VoltLab.png"])) as preview:
        preview.verify()
    raw = exported["VoltLab-原始-1.csv"]
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw)))
    assert len(rows) > len(expected.samples)
    dst = tmp_path / "portable.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: dst)
    assert call(api, "copyRecord", dict(file=start["record"]))["closed"]
    reopened = Api()
    (files, selected), use, restored = call(reopened, "restore", dst.name)
    assert use == settings and restored == "complete" and len(selected) == 1
    assert len(files) == (2 if method == "PSA" else 1)
    assert call(reopened, "preview", dict(ids=selected, o=use))


@pytest.mark.parametrize("stop", [True, False])
def test_psa_follows_independent_clocks_and_restores_deposition_mark(api, tmp_path, monkeypatch, stop):
    trace = synthetic(simulate(monkeypatch), "PSA")
    waiting, proceed = threading.Event(), threading.Event()
    monkeypatch.setattr(we1_check, "acquire", saved_driver(trace, waiting=waiting, proceed=proceed))
    start = call(api, "instrumentWe1Start", dict(PAYLOAD, method="PSA"))
    try:
        assert waiting.wait(3), api._session.error
        live = wait_for_frame(api)
        assert live["state"] == "running" and live["capture"]["independent"]
        assert live["capture"]["counts"][0] == 0 and live["capture"]["channel"] == 1
        assert live["frame"] and live["total"] is None
        assert not api.call("pause", True)["ok"]
        assert not api.call("instrumentWe1Start", PAYLOAD)["ok"]
        assert not api.call("channelLive", dict(record=start["record"], channel=0))["ok"]
        mark = call(api, "pin", dict(note="沉积阶段"))
        assert not api.call("end", dict(record="other.vlt"))["ok"]
        if stop:
            final = call(api, "end", dict(record=start["record"]))
        else:
            proceed.set()
            api._session.thread.join(4)
            final = call(api, "poll")
        assert final["state"] == ("stopped" if stop else "complete"), final
        assert final["capture"]["channel"] == (1 if stop else 0)
        path = tmp_path / start["record"]
        available = sessions.timeline(path)
        assert available[0]["note"] == "沉积阶段" and available[0]["available"]
        (_, ids), opts, state = call(api, "restore", dict(file=path.name, revision=mark, cut=True))
        assert state == "bookmark" and len(ids) == 1 and opts["capture"]["channel"] == 0
        name, data = api._items[ids[0]]
        assert data[0] == "t" and len(data[1]) == available[0]["points"]
        assert "WE1 原始记录" not in name.metadata and "端口关闭" not in name.metadata
    finally:
        proceed.set()


@pytest.mark.parametrize("failure", ["raw", "final"])
def test_bad_stream_remains_a_recoverable_incomplete_record(api, tmp_path, monkeypatch, failure):
    trace = synthetic(simulate(monkeypatch))
    monkeypatch.setattr(we1_check, "acquire", saved_driver(trace, failure=failure))
    start = call(api, "instrumentWe1Start", PAYLOAD)
    api._session.thread.join(4)
    final = call(api, "end", dict(record=start["record"]))
    assert final["state"] == "error" and final["error"], final
    result = sessions.load(tmp_path / start["record"])
    assert result[2] == "incomplete"
    assert len(result[0][0][1][1]) == (0 if failure == "raw" else 50)


def test_start_rejects_unknown_settings_wiring_and_port_before_open(api, monkeypatch):
    monkeypatch.setattr(we1_check, "acquire", lambda *a, **kw: pytest.fail("opened port"))
    for edit in (
        dict(target="remote"),
        dict(port="COM1"),
        dict(we1Connected=1),
        dict(method="HMV"),
        dict(method="LSV"),
        dict(reverse=1),
        dict(cpSegments=5),
        dict(options={"ref": {"kind": "sce"}}),
        dict(program=[2]),
    ):
        assert not api.call("instrumentWe1Start", dict(PAYLOAD, **edit))["ok"]
    assert api._session is None


def test_packaged_local_suite_stops_at_first_error_and_keeps_previous_evidence(
    api, tmp_path, monkeypatch
):
    import json

    from voltlab.__main__ import main
    from voltlab.acquisition import link660

    simulated = simulate(monkeypatch)
    monkeypatch.setattr(link660, "candidates", lambda: [PORT])
    traces = [synthetic(simulated, "i-t"), synthetic(simulated, "i-t", True)]
    calls = []

    def acquire(*args, **kw):
        calls.append(kw["method"])
        if len(calls) > 2:
            pytest.fail("automatic retry after failure")
        return saved_driver(traces[len(calls) - 1], failure="raw" if len(calls) == 2 else None)(
            *args, **kw
        )

    monkeypatch.setattr(we1_check, "acquire", acquire)
    log = tmp_path / "run.jsonl"
    argv = ["--local-we1", "--port", PORT, "--log", str(log), "--we1-connected", "--suite"]
    assert main(argv) == 1
    events = [json.loads(r) for r in log.read_text("utf-8").splitlines()]
    assert [row["event"] for row in events] == ["start", "verified", "failure"], events
    assert events[1]["counts"] == [100]
    assert events[0]["connection"] == "local-usb" and events[0]["cases"] == 12
    assert events[2]["reverse"] and len(calls) == 2
    assert main(argv) == 1 and len(calls) == 2


def test_local_arguments_cannot_skip_confirmations(api, tmp_path, monkeypatch):
    from voltlab.__main__ import main
    from voltlab.acquisition import link660

    monkeypatch.setattr(link660, "candidates", lambda: pytest.fail("looked up a port"))
    log = tmp_path / "never.jsonl"
    base = ["--local-we1", "--port", PORT, "--log", str(log)]
    with pytest.raises(SystemExit) as e:
        main([*base, "--method", "CP"])
    assert e.value.code == 2
    for extra in (
        ["--method", "HMV"],
        ["--method", "CP", "--rde-disconnected"],
        ["--method", "PSA", "--stop"],
        ["--suite", "--reverse"],
        ["--suite", "--stop"],
        ["--method", "BE", "--cp-segments", "2"],
        ["--recover-after-power-cycle", "--reverse"],
        ["--recover-after-power-cycle", "--rde-disconnected"],
    ):
        assert main([*base, "--we1-connected", *extra]) == 2
    assert not log.exists()


def test_packaged_recovery_uses_desktop_path_and_never_runs_measurement(api, tmp_path, monkeypatch):
    import json

    from voltlab.__main__ import main

    monkeypatch.setattr(we1_check, "acquire", lambda *a, **p: pytest.fail("Started a measurement"))
    monkeypatch.setattr(capture.device_gate, "blocked", lambda port: port == PORT)
    applied = []

    def recover(port, *, trace):
        applied.append(port)
        trace.update(opened=True, closed=True, exit_sequence="sent")

    monkeypatch.setattr(we1_check, "recover", recover)
    log = tmp_path / "idle.jsonl"
    opts = ["--local-we1", "--port", PORT, "--log", str(log), "--recover-after-power-cycle"]
    with pytest.raises(SystemExit):
        main(opts)
    assert not log.exists() and not applied
    assert main(opts + ["--we1-connected"]) == 0
    start, result = [json.loads(r) for r in log.read_text("utf-8").splitlines()]
    assert start["cases"] == 0 and applied == [PORT]
    assert result["event"] == "recovery" and result["ok"] and result["trace"]["closed"]


def test_we1_modified_metadata_rejected_on_reopen(api, tmp_path, monkeypatch):
    import json
    import sqlite3
    from contextlib import closing

    trace = synthetic(simulate(monkeypatch))
    monkeypatch.setattr(we1_check, "acquire", saved_driver(trace))
    reply = call(api, "instrumentWe1Start", PAYLOAD)
    api._session.thread.join(4)
    path = tmp_path / reply["record"]
    assert call(api, "end")["state"] == "complete"
    with closing(sqlite3.connect(path)) as db, db:
        data = json.loads(db.execute("select meta from run").fetchone()[0])
        data[0][6]["端口关闭"] = False
        db.execute("update run set meta=?", (json.dumps(data),))
    with pytest.raises(ValueError, match="独立原码"):
        sessions.load(path)


def test_filesystem_stall_does_not_block_serial_callbacks(api, monkeypatch):
    trace = synthetic(simulate(monkeypatch), "i-t")
    disk, drain, read_all = (threading.Event() for _ in range(3))
    write = sessions.Recorder.write

    def slow_write(self, *args, **kw):
        disk.set()
        assert drain.wait(3)
        return write(self, *args, **kw)

    def paced(port, *, trace, on_ready, on_point, on_monitor, **options):
        def point(row):
            on_point(row)
            if row["index"] == 2:
                assert disk.wait(3)

        original(port, trace=trace, on_ready=on_ready, on_point=point, on_monitor=on_monitor, **options)
        read_all.set()

    original = saved_driver(trace)
    monkeypatch.setattr(sessions.Recorder, "write", slow_write)
    monkeypatch.setattr(we1_check, "acquire", paced)
    call(api, "instrumentWe1Start", dict(PAYLOAD, method="i-t"))
    try:
        assert read_all.wait(3), api._session.error
        assert api._session.counts == [0]
    finally:
        drain.set()
    api._session.thread.join(4)
    assert api._session.state == "complete" and api._session.counts == [100]


@pytest.mark.parametrize("when", ["prepare", "receive"])
def test_disk_failure_refuses_output_or_requests_serial_stop(api, monkeypatch, when):
    trace = synthetic(simulate(monkeypatch), "i-t")
    launched, closed = threading.Event(), threading.Event()

    def disk_error(*a, **kw):
        raise OSError("test disk error")

    def acquire(port, *, trace, on_ready, on_point, on_monitor, cancel, **kw):
        series = original["series"]
        trace.update(opened=True, closed=False)
        try:
            if not on_ready(
                original["firmware"], original["ratio"], original["calibration"], verify(original).spec
            ):
                trace["series"] = dict(state="cancelled")
                raise InterruptedError
            launched.set()
            trace["exit_sequence"] = "pending"
            for row in series["readings"][:2]:
                on_point(row)
            until = monotonic() + 3
            while not cancel():
                assert monotonic() < until
                sleep(0.01)
            trace.update(exit_sequence="sent", series=dict(state="interrupted"))
            raise InterruptedError
        finally:
            trace["closed"] = True
            closed.set()

    original = trace
    monkeypatch.setattr(sessions.Recorder, "__init__" if when == "prepare" else "write", disk_error)
    monkeypatch.setattr(we1_check, "acquire", acquire)
    call(api, "instrumentWe1Start", dict(PAYLOAD, method="i-t"))
    api._session.thread.join(5)
    assert closed.is_set() and launched.is_set() is (when == "receive")
    assert api._session.state == "error" and "test disk error" in api._session.error
