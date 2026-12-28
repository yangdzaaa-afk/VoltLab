"""Desktop bench recording, real storage and plotting, synthetic USB driver."""

import threading

import numpy as np
import pytest

from voltlab.acquisition import ocpt_run
from voltlab.acquisition.decoders.adc import Channel, single
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.workflow import sessions
from voltlab.workflow.instrument import ARRIVAL

PAYLOAD = dict(
    port="COM8",
    confirmed=True,
    interval=0.1,
    points=12,
    options=dict(ref=dict(kind="ag3", ph=7, temp=25), area="", basis="rhe"),
)
SPEC = Channel("OCPT", 4, 12, 10.0, 0.007, 0.99, 9.8, single(0.1), divider=40000)


@pytest.fixture
def bench(monkeypatch, tmp_path):
    monkeypatch.delenv("VOLTLAB_STATION", raising=False)
    api = Api()
    release, ready = threading.Event(), threading.Event()
    args = {"release": release, "ready": ready}

    def driver(port, *, interval, points, confirmed, trace, received, ready, cancel):
        assert (port, interval, points, confirmed) == ("COM8", 0.1, 12, True)
        if args.get("failure") == "before":
            raise IOError("没有固件响应")
        trace.update(
            firmware={"version": "22.02"}, exit_sequence="pending", series={"state": "initializing"}
        )
        ready(SPEC)
        for i in range(points):
            if i == 4:
                args["ready"].set()
                if args.get("failure") == "during":
                    raise IOError("测试掉线")
                while not release.wait(0.01):
                    if cancel():
                        break
            if cancel():
                break
            received(((32768 + i) * 40000).to_bytes(4, "little"), 0.19 + 0.1 * i)
        trace.update(
            closed=True, exit_sequence="sent", series=dict(state="cancelled" if cancel() else "complete")
        )

    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(ocpt_run, "acquire", driver)
    yield api, args
    release.set()
    api._shutdown()


def call(api, cmd, p=None):
    r = api.call(cmd, p)
    assert r["ok"], r
    return r["value"]


@pytest.mark.parametrize("cancel", [True, False])
def test_record_restore(bench, cancel):
    api, args = bench
    info = call(api, "instrumentInfo")
    assert info["ports"] == ["COM8"]
    reply = call(api, "instrumentStart", PAYLOAD)
    assert reply["files"][0][1:3] == ("V", 0)
    assert reply["options"]["basis"] == "raw" and float(reply["options"]["shift"]) > 0.6
    run = api._session
    assert args["ready"].wait(2), run.error
    view = call(api, "poll")
    assert view["frame"] and view["capture"]["origin"] == "isolated" and view["points"] == 4
    assert not api.call("instrumentStart", PAYLOAD)["ok"]
    assert not api.call("probe", {})["ok"]
    assert not api.call("pause", True)["ok"] and not run.paused.is_set()
    snap = call(api, "pin", dict(note="test"))
    assert snap == 1
    assert sessions.load(run.path)[2] == "incomplete"
    if not cancel:
        args["release"].set()
        run.thread.join(3)
    final = call(api, "end")
    expected = 4 if cancel else 12
    assert final["points"] == expected and final["library"]["ids"] == [0]
    assert final["state"] == ("stopped" if cancel else "complete")
    assert len(api._items) == 1
    data, settings, state = sessions.load(run.path)
    assert state == final["state"]
    assert settings["capture"]["origin"] == "isolated"
    name, (_, t, y, _) = data[0]
    assert name.metadata["端口关闭"] and name.metadata["退出序列"] == "已发送"
    assert "空载" in name.metadata["电位说明"]
    assert np.array_equal(name.source[ARRIVAL], 0.19 + np.arange(expected) * 0.1)
    assert np.array_equal(t, [single((i + 1) * SPEC.interval) for i in range(expected)])
    assert np.array_equal(name.source["原码字节 1–4 / LE"], (32768 + np.arange(expected)) * 40000)
    assert len(y) == expected
    mark = sessions.load(run.path, snap, cut=True)[0][0][0]
    assert mark.metadata["有效点数"] == 4 and "端口关闭" not in mark.metadata
    assert len(mark.source[ARRIVAL]) == 4


@pytest.mark.parametrize("when", ["before", "during"])
def test_failure(bench, when):
    api, args = bench
    args["failure"] = when
    call(api, "instrumentStart", PAYLOAD)
    api._session.thread.join(3)
    final = call(api, "poll")
    assert not api._capture.pending
    if when == "before":
        assert not api._session.path.exists() and not api._items
        assert "固件" in final["capture"]["issue"]
    else:
        assert len(api._items) == 1 and "退出未确认" in final["capture"]["issue"]
        assert sessions.load(api._session.path)[2] == "stopped"


def test_preflight(bench):
    api, args = bench
    for change in [
        dict(interval=0.13),
        dict(points=10000),
        dict(port="COM1"),
        dict(confirmed=1),
        dict(options={}),
    ]:
        assert not api.call("instrumentStart", dict(PAYLOAD, **change))["ok"]
    assert api._session is None and not api._capture.pending


def test_stop_does_not_wait_for_renderer_or_stop_another_record(bench):
    from voltlab.desktop import app

    api, args = bench
    reply = call(api, "instrumentStart", PAYLOAD)
    assert args["ready"].wait(2)
    run = api._session
    assert not api.call("end", {"record": "stale.vlt"})["ok"]
    assert not run.stop.is_set()
    results = []
    worker = threading.Thread(target=lambda: results.append(api.call("end", {"record": reply["record"]})))
    with app.lock:
        worker.start()
        assert run.stop.wait(1)
        run.thread.join(2)
        assert not run.thread.is_alive()
        assert not results
    worker.join(2)
    assert results[0]["ok"] and results[0]["value"]["state"] == "stopped"


def test_one_point_is_recoverable_without_creating_a_curve(bench, monkeypatch):
    api, _ = bench

    def one(port, *, trace, ready, received, **kw):
        trace.update(firmware=dict(version="22.02"))
        ready(SPEC)
        received((32768 * 40000).to_bytes(4, "little"), 0.191)
        trace.update(closed=True, exit_sequence="sent", series=dict(state="cancelled"))

    monkeypatch.setattr(ocpt_run, "acquire", one)
    reply = call(api, "instrumentStart", PAYLOAD)
    api._session.thread.join(2)
    final = call(api, "end")
    assert final["points"] == 1 and not final["library"]["ids"] and not api._items
    with pytest.raises(ValueError, match="两个点"):
        sessions.load(api._session.path)
    reading = call(api, "restore", reply["record"])
    assert not api._items and reading["closed"]
    assert dict(reading["single"])[ARRIVAL] == 0.191
    assert dict(reading["single"])["原码字节 1–4 / LE"] == 32768 * 40000
