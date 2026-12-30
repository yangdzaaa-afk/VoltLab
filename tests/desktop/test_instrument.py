"""Desktop bench recording, real storage and plotting, synthetic USB driver."""

import json
import threading
from pathlib import Path
from types import SimpleNamespace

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


def test_local_detection_does_not_touch_a_configured_remote(bench, monkeypatch):
    api, _ = bench
    monkeypatch.setenv("VOLTLAB_STATION", "unavailable-profile")

    def not_local():
        pytest.fail("Local detection must not read the SSH profile")

    monkeypatch.setattr(capture.station, "configured", not_local)
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: True)
    info = call(api, "instrumentInfo")
    assert info["target"] == "本机 USB" and info["ports"] == info["blockedPorts"] == ["COM8"]
    assert info["remote"]["available"] is False and api._capture.station is None
    start = api.call("instrumentStart", PAYLOAD)
    assert not start["ok"] and start["error"] == capture.device_gate.BLOCKED
    assert api._session is None


def test_remote_detection_requires_selection_and_does_not_hide_local_ports(bench, monkeypatch):
    api, _ = bench
    monkeypatch.setenv("VOLTLAB_STATION", "test-profile")
    checks = []
    remote = SimpleNamespace(port="COM3", check=lambda: checks.append("checked"))
    monkeypatch.setattr(capture.station, "configured", lambda: remote)
    assert not call(api, "instrumentInfo")["remote"]["available"] and not checks
    info = call(api, "instrumentInfo", dict(target="remote"))
    assert info["ports"] == ["COM8"] and info["remote"]["available"] and checks == ["checked"]
    assert api._capture.station is remote

    def unavailable():
        raise ValueError("远程配置无法读取")

    monkeypatch.setattr(capture.station, "configured", unavailable)
    info = call(api, "instrumentInfo", dict(target="remote"))
    assert info["ports"] == ["COM8"] and not info["remote"]["available"] and info["remote"]["issue"]
    assert api._capture.station is None
    assert call(api, "instrumentInfo", dict(target="local"))["ports"] == ["COM8"]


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
    assert np.array_equal(name.source["ADC 校正电压 / V"], -y)
    assert len(y) == expected
    mark = sessions.load(run.path, snap, cut=True)[0][0][0]
    if cancel:
        assert name.metadata["请求停止时已收点数"] == 4
        assert name.metadata["停止后收齐点数"] == 0
        assert final["capture"]["stopAt"] == 4 and final["capture"]["afterStop"] == 0
    else:
        assert "请求停止时已收点数" not in name.metadata and "stopAt" not in final["capture"]
    assert mark.metadata["有效点数"] == 4 and "端口关闭" not in mark.metadata
    assert "请求停止时已收点数" not in mark.metadata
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
        diag = final["capture"]["diagnostic"]
        path = Path(diag.pop("诊断文件"))
        assert path.parent == api._session.path.parent / "诊断"
        assert path.name.endswith(".usb.json") and json.loads(path.read_text(encoding="utf-8")) == diag
        assert (
            diag["端口关闭"] == "未确认"
            and diag["已收点数"] == 0
            and diag["失败环节"] == "连接与通道核对"
        )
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


def test_window_close_uses_normal_driver_stop_and_saves_the_received_prefix(bench):
    api, args = bench
    call(api, "instrumentStart", PAYLOAD)
    assert args["ready"].wait(2)
    run = api._session
    call(api, "pin", dict(note="关闭前的标记"))
    assert "停止采集" in api._before_close()
    run.thread.join(3)
    assert api._before_close() is None
    info = call(api, "poll")
    assert info["state"] == "stopped" and info["points"] == 4
    rows, _, state = sessions.load(run.path)
    assert state == "stopped" and len(rows[0][1][1]) == 4
    assert rows[0][0].metadata["端口关闭"] and rows[0][0].metadata["退出序列"] == "已发送"
    assert sessions.timeline(run.path)[0]["note"] == "关闭前的标记"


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


@pytest.mark.parametrize("method", ["i-t", "CV", "LSV", "SCV", "TAFEL", "CA", "CC", "STEP"])
@pytest.mark.parametrize("single_point", [False, True])
def test_resistor_desktop(bench, monkeypatch, method, single_point):
    from voltlab.acquisition import dummy
    from voltlab.workflow.pipeline import prepare

    api, _ = bench
    req = (
        dict(method=method, mv=5) if method == "i-t" else dict(method=method, width=20, rate=20, up=False)
    )
    if method in dummy.STEPS:
        req = dict(method=method, width=15, hold_ms=2000, segments=2, up=False)
    if method == "STEP":
        req = dict(method=method, levels=[5, -5, 0], durations_ms=[100, 150, 50], sample_ms=50, cycles=3)
    plan = dummy.resolve(req, *((0.1, 12) if method == "i-t" else (None, None)))
    spec = plan.channel(dict(zero=0.0, gain=1.0))
    count = 1 if single_point else plan.count
    check = dict(passed=True, potential_V=0.0)

    def driver(port, *, confirmed, internal, interval, points, trace, received, ready, cancel):
        assert port == "COM8" and confirmed is True and internal == req and not cancel()
        assert dummy.resolve(internal, interval, points) == plan
        trace.update(firmware=dict(version="22.02"), connection_check=check)
        ready(spec)
        for i in range(count):
            received(((32768 + i) * spec.divider).to_bytes(spec.size, "little"), 0.1 + i * plan.interval)
        trace.update(
            closed=True,
            exit_sequence="sent",
            series=dict(state="cancelled" if single_point else "complete"),
        )

    monkeypatch.setattr(dummy, "acquire", driver)
    start = call(
        api,
        "instrumentStart",
        dict(
            PAYLOAD,
            interval=plan.interval,
            points=plan.count,
            internal=req,
            options=dict(PAYLOAD["options"], area="2", r=15),
        ),
    )
    assert start["files"][0][5] == "internal" and start["options"]["capture"]["origin"] == "internal"
    assert (
        not start["options"]["shift"]
        and not start["options"].get("area")
        and not start["options"].get("ref")
    )
    run = api._session
    run.thread.join(2)
    data = call(api, "poll")
    assert data["points"] == count and data["state"] == ("stopped" if single_point else "complete")
    if single_point:
        assert not api._items
        result = call(api, "restore", start["record"])
        assert result["closed"] and "内置电阻" in result["title"]
        assert dict(result["single"])["电流 / A"] == 0
        return
    assert data["frame"] and not data["capture"]["issue"]
    items, o, state = sessions.load(run.path)
    name, (kind, x, y, _) = items[0]
    assert name.technique == method and name.metadata["内置电阻"] is True
    assert name.metadata["启动检查"] == check and name.metadata["溢出点数"] == 0
    assert ("接收累积电量 / C" in name.source) == (method in ("CV", "LSV", "i-t", "CA", "STEP"))
    assert np.array_equal(x, list(dummy.coordinates(plan, spec)))
    assert np.array_equal(name.source[run.raw_key], (32768 + np.arange(count)) * spec.divider)
    decoder = dummy.Decoder(spec)
    readings = [
        decoder(int(c).to_bytes(spec.size, "little"), i) for i, c in enumerate(name.source[run.raw_key])
    ]
    assert np.array_equal(name.source["ADC 校正电压 / V"], [q.volts for q in readings])
    assert np.array_equal(y, [q.value for q in readings])
    assert len(y) == count and kind == {"CC": "C", "CA": "t", "i-t": "t", "STEP": "t"}.get(method, "E")
    if method == "STEP":
        from voltlab.data.bench import statistics

        assert name.metadata["检查设置"] == req
        assert name.metadata["各段时长 / ms"] == [100, 150, 50]
        assert name.metadata["各段点数"] == [2, 3, 1]
        report = prepare(items, dict(o, mode="chargeTime"))
        assert report.stages["unit"] == "mV"
        assert (
            len(report.stages["rows"]) == report.stages["complete"] == req["cycles"] * len(req["levels"])
        )
        assert sum(r["charge"] for r in report.stages["rows"]) == pytest.approx(readings[-1].charge * 1e6)
        assert report.stages["rows"][3]["cycle"] == 2
        for i, (cycle, phase, mv) in enumerate(plan.schedule()):
            assert name.source["循环号"][i] == cycle
            assert name.source["阶跃号"][i] == phase
            assert name.source["名义阶跃电位 / V"][i] == mv / 1000
            edge = statistics([(name, (kind, x[: i + 1], y[: i + 1], None))])
            first = (cycle - 1) * 6 + [0, 2, 5][phase - 1]
            assert (edge["cycle"], edge["phase"], edge["stepMv"]) == (cycle, phase, mv)
            assert edge["segmentMean"] == pytest.approx(np.mean(y[first : i + 1]) * 1e6)
            assert edge["charge"] == pytest.approx(readings[i].charge * 1e6)
        labels, rows, _ = prepare(items, dict(o, mode="chargeTime"))
        assert labels[1] == "Charge (nC)"
        assert np.allclose(rows[0][2], [p.charge * 1e9 for p in readings], rtol=1e-12, atol=0)
        with pytest.raises(ValueError):
            prepare(items, dict(o, mode="currentRatio"))
    if method in dummy.STEPS:
        from voltlab.workflow.pipeline import portion

        assert np.array_equal(
            name.source["名义阶跃电位 / V"], np.repeat([-0.015, 0 if method == "CC" else 0.015], 100)
        )
        if method == "CC":
            assert np.array_equal(name.source["电流 / A"], [q.current for q in readings])
        saved = prepare(items, dict(o)).bench
        cut = prepare(portion(items, 50), dict(o)).bench
        assert cut["phase"] == 1 and saved["phase"] == 2
        stages = prepare(items, dict(o)).stages
        assert not stages["estimated"] and stages["groups"] == stages["complete"] == 2
        assert stages["rows"][1]["level"] == (0 if method == "CC" else 15)
        assert sum(r["charge"] for r in stages["rows"]) == pytest.approx(saved["charge"])
        assert stages["rows"][0]["tailCount"] == 20
        assert cut["charge"] == pytest.approx(readings[99].charge * 1e6)
        assert saved["segmentMean"] == pytest.approx(np.mean([q.current for q in readings[100:]]) * 1e6)
    opts = dict(o, area="2", shift="0.6", r="10", currentSign="cathodic")
    labels, _, _ = prepare(items, opts)
    assert not opts["area"] and not opts["shift"] and not opts["r"] and opts["currentSign"] == "record"
    assert not any("RHE" in key for key in labels)
    if kind == "E":
        assert labels[0] == "Applied potential (mV)"
        assert np.array_equal(prepare(items, opts)[1][0][1], x * 1000)
        assert name.scan == plan.rate == start["files"][0][3]
    with pytest.raises(ValueError, match="分开"):
        prepare([items[0], ("sample", items[0][1])], o)
    (files, ids), restored, final_state = call(api, "restore", start["record"])
    assert files[ids[0]][5] == "internal" and final_state == state
    assert restored["capture"]["origin"] == "internal"


@pytest.mark.parametrize(
    "bad",
    [
        dict(method="i-t", mv=100),
        dict(method="cc"),
        dict(method="CV", width=20, rate=10, up=1),
        dict(method="i-t", mv=5, external=True),
    ],
)
def test_invalid_internal_desktop_is_not_an_ocpt_fallback(bench, bad):
    api, _ = bench
    for command in ("instrumentSpot", "instrumentStart"):
        assert not api.call(command, dict(PAYLOAD, internal=bad))["ok"]
    assert api._session is None and not api._capture.pending


def test_bench_regression_uses_visible_prefix_and_rejects_overflow():
    from voltlab.data import TraceName, bench
    from voltlab.workflow.pipeline import portion, prepare

    name = TraceName("check")
    name.technique = "CV"
    name.scan = 10
    name.metadata = {
        "内置电阻": True,
        "扫速 / (mV/s)": 10,
        "溢出点数": 0,
        "有效点数": 10,
        "格式": "VoltLab USB",
    }
    name.source = {"溢出标志": np.zeros(10)}
    x = np.arange(10) * 0.001
    y = x * 0.001 - 2e-7
    y[7:] += 5e-6
    item = [(name, ("E", x, y, None))]
    result = prepare(portion(item, 50), {"mode": "raw"})
    assert result.bench["resistance"] == pytest.approx(1000)
    assert result.bench["intercept"] == pytest.approx(-0.2)
    assert result.bench["n"] == 5
    assert "resistance" not in bench.statistics(portion(item, 20))
    assert bench.statistics(item)["resistance"] != pytest.approx(1000)
    name.metadata["溢出点数"] = 1
    assert "resistance" not in bench.statistics(item)
    name.metadata["溢出点数"] = 0
    time = bench.statistics([(name, ("t", x, y, None))])
    assert time["mean"] == pytest.approx(y.mean() * 1e6)
    assert time["sigma"] == pytest.approx(y.std(ddof=1) * 1e6)
    assert bench.statistics(item + item) == {"traces": 2}


def test_pilot_usb_scan_units_only_fix_verified_match(tmp_path):
    from voltlab.data import TraceName
    from voltlab.workflow.sessions import Recorder, describe_items

    name = TraceName("CV")
    name.technique = "CV"
    name.scan = 0.01
    name.metadata = {
        "内置电阻": True,
        "格式": "VoltLab USB",
        "扫速 / (mV/s)": 10,
        "检查设置": dict(rate=10),
    }
    items = [(name, ("E", np.array([0.001, 0.002]), np.array([1e-6, 2e-6]), None))]
    for enabled in (True, False):
        name.metadata["内置电阻"] = enabled
        path = tmp_path / f"pilot-{enabled}.vlt"
        recorder = Recorder(path, describe_items(items), "{}", "instrument")
        try:
            recorder.write(sessions.iter_blocks(items, [0], [2]), state="complete")
        finally:
            recorder.close()
        n = sessions.load(path)[0][0][0]
        assert n.scan == (10 if enabled else 0.01)


@pytest.mark.parametrize("width,divider", [(4, 40000), (5, 200000)])
def test_pilot_usb_reported_volts_recovered_without_touching_raw(width, divider):
    from voltlab.acquisition.decoders.adc import word
    from voltlab.data import TraceName
    from voltlab.workflow.storage.channels import restore_usb_volts

    n = TraceName("pilot")
    n.metadata = {
        "格式": "VoltLab USB",
        "每点字节数": width,
        "ADC 满标度 / V": 10.0,
        "ADC 零点 / V": 0.002,
        "ADC 增益": 0.999,
        "累积除数": divider,
    }
    codes = [(32768 + i) * divider + i + 1 for i in range(8)]
    raw = [k.to_bytes(width, "little") for k in codes]
    tag = f"原码字节 1–{width} / LE"
    column = "ADC 校正电压 / V"
    n.source = {tag: np.asarray(codes, dtype=float), column: np.zeros(len(raw))}
    with pytest.raises(ValueError, match="辅助列"):
        restore_usb_volts(n)
    n.source[column] = np.array([word(a) for a in raw])
    c = Channel("OCPT", width, 8, 10, 0.002, 0.999, 9.8, 0.1, divider=divider)
    restore_usb_volts(n)
    restore_usb_volts(n)
    assert np.array_equal(n.source[tag], codes)
    assert np.array_equal(n.source[column], [c.sample(a, i, 0).volts for i, a in enumerate(raw)])


@pytest.mark.parametrize("method", ["SWV", "DPV", "NPV", "DNPV"])
@pytest.mark.parametrize("one", [False, True])
def test_pulse_preview_and_archive_are_independent(bench, monkeypatch, method, one):
    from voltlab.acquisition import dummy
    from voltlab.workflow.pipeline import prepare

    request = dict(method=method, width=15, period_ms=200, up=False)
    plan = dummy.resolve(request)
    spec = plan.channel(dict(zero=0.007, gain=0.99))
    channel = 2 if method == "SWV" else 0
    count = 1 if one else plan.count
    api, _ = bench

    def word(i, j):
        # Retain independent low bits even when the combined integer exceeds 2**53.
        return (32768 + 5 * i - 120 * j) * spec.divider + 3 + i + j

    raw = [
        b"".join(word(i, j).to_bytes(w, "little") for j, w in enumerate(spec.widths))
        for i in range(count)
    ]
    expected = [spec.sample(buf, i, 0) for i, buf in enumerate(raw)]

    def driver(port, *, confirmed, internal, interval, points, trace, received, ready, cancel):
        assert internal == request and (interval, points) == (plan.interval, plan.count)
        trace.update(firmware=dict(version="22.02"), connection_check=dict(passed=True))
        ready(spec)
        for i, buf in enumerate(raw):
            received(buf, (i + 1) * interval)
        trace.update(
            closed=True, exit_sequence="sent", series=dict(state="cancelled" if one else "complete")
        )

    monkeypatch.setattr(dummy, "acquire", driver)
    payload = dict(PAYLOAD, internal=request, channel=channel, points=plan.count, interval=plan.interval)
    for bad in (-1, len(spec.labels), True):
        assert not api.call("instrumentStart", dict(payload, channel=bad))["ok"]
    start = call(api, "instrumentStart", payload)
    run = api._session
    run.thread.join(3)
    poll = call(api, "poll")
    assert poll["points"] == count and not poll["capture"]["issue"]
    assert poll["capture"]["channels"] == len(spec.labels)
    assert poll["capture"]["sampleBytes"] == spec.size
    restored = call(api, "restore", start["record"])
    if one:
        single_values = dict(restored["single"])
        for j, label in enumerate(spec.labels):
            assert single_values[(label or "电流") + " / A"] == expected[0].values[j]
        assert restored["closed"] and single_values["原码字节 1–4 / LE"] == word(0, 0)
        return
    (_, ids), opts, state = restored
    assert state == "complete" and len(ids) == 1 and opts["capture"]["channel"] == channel
    items, settings, _ = sessions.load(run.path)
    assert len(items) == len(spec.labels) and not settings["shift"]
    if method == "SWV":
        from voltlab.reporting.preview import frame

        grouped = prepare(items, dict(settings))
        assert grouped.bench["channels"] == spec.labels
        _, _, names, last, labels, geom = frame(grouped, settings)
        assert labels[0] == "Applied potential (mV)" and 14 < max(geom["x"]) < 30
        assert last[0][0] == items[0][1][1][-1] * 1000
        assert [r["label"] for r in geom["traces"]] == list(spec.labels)
        assert all(str(label) in str(nm) for nm, label in zip(names, spec.labels, strict=True))
        assert "channels" not in prepare([items[0], items[0]], dict(settings)).bench
    for j, (name, (kind, x, y, _)) in enumerate(items):
        assert kind == "E" and name.technique == method
        assert np.array_equal(x, list(dummy.coordinates(plan, spec)))
        assert np.array_equal(y, [s.values[j] for s in expected])
        src = name.source
        for k in range(len(spec.widths)):
            assert np.array_equal(
                src[f"原码字节 {4 * k + 1}–{4 * k + 4} / LE"], [word(i, k) for i in range(count)]
            )
            assert np.array_equal(src[f"换算电压 {k + 1} / V"], [s.volts[k] for s in expected])
        check = prepare([items[j]], dict(settings)).bench
        assert check["pulse"] == 200 and check["mean"] == pytest.approx(np.mean(y) * 1e6)
        assert check["last"] == y[-1] * 1e6 and "resistance" not in check
        assert (check["label"] or "") == spec.labels[j]


@pytest.mark.parametrize("method", ["DDPA", "TPA", "DPA"])
@pytest.mark.parametrize("end", ["stop", "disconnect", "single"])
def test_amperometric_switch_mark_and_interruption(bench, monkeypatch, method, end):
    from voltlab.acquisition import dummy

    api, parts = bench
    request = dict(method=method, width=10, up=True, phase_ms=50, cycles=10)
    plan = dummy.resolve(request)
    spec = plan.channel(dict(zero=0.0, gain=1.0))
    payload = dict(PAYLOAD, internal=request, points=10, interval=plan.interval)
    if method == "DDPA":
        payload["plotMode"] = "pulsePairs"
    total = 1 if end == "single" else 4
    raw = [
        b"".join((d * (32750 + 3 * i + q) + 1).to_bytes(5, "little") for q, d in enumerate(spec.divisors))
        for i in range(total)
    ]
    channel = len(spec.labels) - 1

    def driver(port, *, trace, received, ready, cancel, **kw):
        trace.update(
            firmware=dict(version="22.02"), exit_sequence="pending", series=dict(state="receiving")
        )
        ready(spec)
        for i, buf in enumerate(raw):
            received(buf, (i + 1) * plan.interval)
        parts["ready"].set()
        if end != "single":
            while not parts["release"].wait(0.01):
                if cancel():
                    break
        if end == "disconnect":
            raise OSError("模拟传输中断")
        trace.update(closed=True, exit_sequence="sent", series=dict(state="cancelled"))

    monkeypatch.setattr(dummy, "acquire", driver)
    start = call(api, "instrumentStart", payload)
    assert parts["ready"].wait(3)
    run = api._session
    choice = dict(record=run.path.name, channel=channel)
    if end != "single":
        if channel:
            for invalid in (dict(record="old.vlt"), dict(channel=True), dict(channel=channel + 1)):
                assert not api.call("channelLive", dict(choice, **invalid))["ok"]
            assert call(api, "channelLive", choice) == 1
            preview, info, _, settings = run.view()
            assert info["capture"]["channel"] == settings["capture"]["channel"] == channel
            assert preview[0][0].metadata["通道"] == spec.labels[channel]
            assert info["draft"] and info["saved"] == 0
        else:
            assert not api.call("channelLive", choice)["ok"]
        mark = call(api, "pin", {"note": "保留当前位置"})
    if end == "disconnect":
        parts["release"].set()
    if end == "stop":
        call(api, "end", dict(record=run.path.name))
    run.thread.join(3)
    reply = call(api, "poll")
    assert reply["points"] == total and reply["state"] == "stopped"
    assert not api.call("channelLive", choice)["ok"]
    if end == "single":
        record = call(api, "restore", start["record"])
        one = dict(record["single"])
        for j, label in enumerate(spec.labels):
            assert one[(label or "电流") + " / A"] == spec.sample(raw[0], 1, 0).values[j]
        return
    assert reply["capture"]["channel"] == channel
    assert reply["library"]["ids"] == [channel]
    assert ("模拟传输中断" in reply["capture"]["issue"]) == (end == "disconnect")
    items, options, _ = sessions.load(run.path, mark, True)
    assert options["capture"]["channel"] == channel and len(items) == len(spec.labels)
    if method == "DDPA":
        from voltlab.workflow.pulse_review import review

        assert options["mode"] == "pulsePairs"
        for item in items:
            _, table = review([item], options)
            for v, (_, (_, _, expected, _)) in zip(table[-1][1:5], items, strict=True):
                np.testing.assert_array_equal(v, expected)
    for j, (name, (k, x, y, _)) in enumerate(items):
        assert k == "t" and np.array_equal(x, list(dummy.coordinates(plan, spec))[:total])
        assert np.array_equal(y, [spec.sample(buf, i + 1, 0).values[j] for i, buf in enumerate(raw)])
        assert name.metadata["各分量累积除数"] == list(spec.divisors)
        assert name.metadata["采样步骤"] == [1 + v for v in dummy.amperometric.MEASURED[method]]
        assert "累积除数" not in name.metadata
        for q in range(len(spec.divisors)):
            col = name.source[f"原码字节 {q * 5 + 1}–{q * 5 + 5} / LE"]
            assert np.array_equal(col, [int.from_bytes(buf[q * 5 : q * 5 + 5], "little") for buf in raw])


@pytest.mark.parametrize("method", ["ACV", "SHACV"])
def test_ac_channels_and_tail_on_stop(bench, monkeypatch, method):
    from voltlab.acquisition import dummy
    from voltlab.workflow.pipeline import prepare

    api, _ = bench
    request = dict(method=method, width=20, frequency=50, up=True)
    plan = dummy.resolve(request)
    spec = plan.channel(dict(zero=0.007, gain=0.99))
    d = spec.divider * (spec.cycles >> 2)
    blocks = [
        b"".join((d * (32768 + 11 * i + j) + i).to_bytes(5, "little") for j in (15, 26, -5, -27))
        + (32868 + i).to_bytes(2, "little")
        + (32668 + i).to_bytes(2, "little")
        for i in range(7)
    ]
    trailer = "1234" * 12

    def driver(port, *, trace, received, ready, **kw):
        trace.update(
            firmware=dict(version="22.02"), wave=dict(selected=dummy.alternating.identifier(plan))
        )
        ready(spec)
        for i, buf in enumerate(blocks):
            received(buf, (i + 1) * plan.interval)
        trace.update(
            closed=True,
            exit_sequence="sent",
            series=dict(state="cancelled"),
            stop=dict(excess_bytes=24, tail_hex=trailer),
        )

    monkeypatch.setattr(dummy, "acquire", driver)
    payload = dict(PAYLOAD, internal=request, channel=2, points=plan.count, interval=plan.interval)
    call(api, "instrumentStart", payload)
    run = api._session
    run.thread.join(3)
    poll = call(api, "poll")
    assert poll["points"] == 7 and poll["capture"]["sampleBytes"] == 24
    items, options, state = sessions.load(run.path)
    assert state == "stopped" and len(items) == 3 and options["capture"]["channel"] == 2
    assert prepare(items, dict(options)).bench["channels"] == spec.labels
    for idx, (name, (kind, x, y, _)) in enumerate(items):
        meta = name.metadata
        assert kind == "E" and np.array_equal(x, list(dummy.coordinates(plan, spec))[:7])
        assert meta["停止通信"]["tail_hex"] == trailer and meta["提取谐波"] == (
            1 if method == "ACV" else 2
        )
        assert meta["通道"] == spec.labels[idx] and meta["频率 / Hz"] == 50
        assert meta["交流波形核对"]["selected"] == dummy.alternating.identifier(plan)
        assert np.array_equal(y, [spec.sample(b, i + 1, 0).values[idx] for i, b in enumerate(blocks)])
        columns = [col for key, col in name.source.items() if key.startswith("原码字节")]
        assert [
            b"".join(
                int(col[i]).to_bytes(w, "little") for w, col in zip(spec.widths, columns, strict=True)
            )
            for i in range(7)
        ] == blocks
        bench_info = prepare([items[idx]], dict(options)).bench
        assert bench_info["frequency"] == 50 and "resistance" not in bench_info


@pytest.mark.parametrize("fail", ["exit", "save", "limit", None])
def test_zero_diagnostic_is_not_a_sample(bench, monkeypatch, tmp_path, fail):
    import json

    from voltlab.acquisition.checks import offsets

    api, _ = bench
    called = []

    def fake(port, *, confirmed, trace):
        called.append(port)
        assert confirmed is True and port == "COM8"
        trace.update(
            firmware=dict(version="22.02", revision="2022-10-11"),
            closed=True,
            exit_sequence="pending" if fail == "exit" else "sent",
        )
        nums = [32768 * 50000] * 7
        if fail == "limit":
            nums[-1] += 2_000_000
        return offsets.summarize(nums, dict(channel=1, span=10.0, zero=0.0, gain=1.0))

    monkeypatch.setattr(offsets, "check", fake)
    args = dict(port="COM8", confirmed=True)
    for other in (
        dict(internal={}),
        dict(points=6),
        dict(confirmed=False),
        dict(confirmed=1),
        dict(target="remote"),
    ):
        assert not api.call("instrumentOffsets", dict(args, **other))["ok"]
    assert not called
    if fail == "save":
        (tmp_path / "诊断").write_text("not a directory")
    response = api.call("instrumentOffsets", args)
    assert called == ["COM8"] and not api._items and not api._capture.pending
    if fail == "exit":
        assert not response["ok"] and "退出未确认" in response["error"]
        return
    assert response["ok"]
    out = response["value"]
    assert out["closed"] and out["offsets"]["passed"] == (fail != "limit")
    assert not list(tmp_path.glob("*.vlt"))
    if fail == "save":
        assert out["path"] == ""
        return
    (file,) = (tmp_path / "诊断").glob("*.offsets.json")
    assert out.pop("path") == str(file)
    assert json.loads(file.read_text(encoding="utf8")) == out


@pytest.mark.parametrize("count", [1, 3, 6])
def test_ipad_recording(bench, monkeypatch, count):
    from struct import pack

    from voltlab.acquisition import dummy
    from voltlab.workflow.pipeline import prepare

    api, _ = bench
    req = dict(
        method="IPAD", levels=[5, -10, 0, 5, 10, -10], durations_ms=[54, 150, 184, 137, 68, 99], cycles=6
    )
    p = dummy.resolve(req)
    spec = p.channel(dict(zero=0.0, gain=1.0))
    assert spec.interval != single(p.interval)
    raw = [pack("<HHI", 32910 + i, 32710 - i, (32780 + i) * spec.divider + i) for i in range(count)]

    def driver(port, *, confirmed, internal, interval, points, trace, received, ready, cancel):
        assert confirmed and port == "COM8" and dummy.resolve(internal, interval, points) == p
        trace.update(firmware=dict(version="22.02"), connection_check=dict(passed=True, potential_V=0.0))
        ready(spec)
        for i, packet in enumerate(raw):
            received(packet, (i + 1) * p.interval)
        trace.update(
            closed=True,
            exit_sequence="sent",
            series=dict(state="cancelled" if count < p.count else "complete"),
        )

    monkeypatch.setattr(dummy, "acquire", driver)
    start = call(
        api,
        "instrumentStart",
        dict(PAYLOAD, interval=p.interval, points=p.count, internal=req, plotMode="pulseCharge"),
    )
    req["levels"][0] = 0
    run = api._session
    run.thread.join(3)
    result = call(api, "poll")
    assert result["points"] == count and result["state"] == (
        "complete" if count == p.count else "stopped"
    )
    if count == 1:
        single_point = call(api, "restore", start["record"])
        assert dict(single_point["single"])["电流 / A"] > 0
        return
    items, opts, state = sessions.load(run.path)
    name, (kind, x, y, _) = items[0]
    assert name.technique == "IPAD" and kind == "t" and name.metadata["内置电阻"]
    assert name.metadata["检查设置"] == p.settings() and name.metadata["起始电位 / mV"] == 5
    assert name.metadata["积分窗 / ms"] == 354 and name.metadata["周期 / ms"] == 692
    assert "扫描范围 / mV" not in name.metadata
    assert np.array_equal(x, list(dummy.coordinates(p, spec))[:count])
    decode = dummy.Decoder(spec)
    decoded = [decode(b, i) for i, b in enumerate(raw)]
    np.testing.assert_array_equal(y, [r.value for r in decoded])
    for field, j in [("积分平均电压 / V", 0), ("过载检测最高电压 / V", 1), ("过载检测最低电压 / V", 2)]:
        np.testing.assert_array_equal(name.source[field], [r.components[j] for r in decoded])
    np.testing.assert_array_equal(name.source["整周期折算电量 / C"], [r.charge for r in decoded])
    from voltlab.workflow.pulse_review import review

    assert opts["mode"] == "pulseCharge"
    _, table = review(items, opts)
    np.testing.assert_allclose(table[-1][-2], np.cumsum(0.354 * y))
    np.testing.assert_array_equal(table[-1][-1], [r.charge for r in decoded])
    for a, b in ((0, 2), (2, 4), (4, 8)):
        np.testing.assert_array_equal(
            name.source[f"原码字节 {a + 1}–{b} / LE"], [int.from_bytes(row[a:b], "little") for row in raw]
        )
    assert not any("RHE" in label for label in prepare(items, opts)[0])
    assert call(api, "restore", start["record"])[2] == state


@pytest.mark.parametrize("count", [1, 4, 6, 9, 16])
def test_ssf_recording(bench, monkeypatch, count):
    from struct import pack

    from voltlab.acquisition import dummy
    from voltlab.workflow.pipeline import prepare

    api, _ = bench
    req = dict(
        method="SSF", sample_ms=50, increment=4, pairs=[[-10, 10, 20, 5, 150], [10, -6, 10, 0, 200]]
    )
    p = dummy.resolve(req)
    spec = p.channel(dict(zero=0.0, gain=1.0))
    raw = [
        b"".join(pack("<I", (32780 + j + i) * z.divider + i) for j in range(z.reads))
        for i, z in enumerate(p.positions[:count])
    ]

    def driver(port, *, confirmed, internal, interval, points, trace, received, ready, cancel):
        assert confirmed and port == "COM8" and dummy.resolve(internal, interval, points) == p
        trace.update(firmware=dict(version="22.02"), connection_check=dict(passed=True, potential_V=0.0))
        ready(spec)
        for pos, data in zip(p.positions[:count], raw, strict=True):
            received(data, pos.elapsed_ms / 1000 + 0.003)
        trace.update(
            closed=True,
            exit_sequence="sent",
            series=dict(state="cancelled" if count < p.count else "complete"),
        )

    monkeypatch.setattr(dummy, "acquire", driver)
    start = call(api, "instrumentStart", dict(PAYLOAD, interval=p.interval, points=p.count, internal=req))
    req["pairs"][0][0] = 50
    run = api._session
    run.thread.join(3)
    result = call(api, "poll")
    assert result["points"] == count and result["state"] == (
        "complete" if count == p.count else "stopped"
    )
    if count == 1:
        assert dict(call(api, "restore", start["record"])["single"])["电流 / A"] > 0
        return
    items, opts, state = sessions.load(run.path)
    name, (kind, x, y, _) = items[0]
    assert kind == "t" and name.technique == "SSF" and name.metadata["检查设置"] == p.settings()
    assert name.metadata["计划时长 / s"] == p.duration and "采样间隔 / s" not in name.metadata
    assert np.array_equal(x, list(dummy.coordinates(p, spec))[:count])
    dec = dummy.Decoder(spec)
    points = [dec(b, i) for i, b in enumerate(raw)]
    np.testing.assert_array_equal(y, [r.value for r in points])
    np.testing.assert_array_equal(name.source["阶跃段内累积电量 / C"], [r.charge or 0 for r in points])
    for i, b in enumerate(raw):
        assert b == b"".join(
            pack("<I", int(name.source[f"原码 {j + 1} / uint32 LE"][i]))
            for j in range(int(name.source["原码个数"][i]))
        )
    report = prepare(items, opts)
    assert report.bench["phase"] == p.positions[count - 1].segment
    assert report.bench["segmentCount"] == p.positions[count - 1].step
    rows = report.stages["rows"]
    assert report.stages["groups"] == 4
    assert rows[-1]["step"] == report.bench["phase"]
    assert rows[-1]["n"] == report.bench["segmentCount"]
    assert rows[0]["sweep"] and rows[0]["charge"] is None and rows[0]["tail"] is None
    for row in rows:
        if not row["sweep"]:
            assert row["charge"] == pytest.approx(points[row["last"] - 1].charge * 1e6)
            assert (row["tail"] is not None) == row["complete"]
    sweep = prepare(items, dict(opts, mode="ssfSweep"))
    assert sweep[0][0] == "Applied potential (mV)"
    np.testing.assert_array_equal(sweep[1][0][1], [-6, -2, 2, 6, 10][:count])
    if count >= 6:
        holds = prepare(items, dict(opts, mode="ssfHold"))
        assert holds[0][0] == "Time in step (s)"
        assert len(holds[1]) == (2 if count > 12 else 1)
    else:
        with pytest.raises(ValueError, match="还没有"):
            prepare(items, dict(opts, mode="ssfHold"))
    assert call(api, "restore", start["record"])[2] == state


@pytest.mark.parametrize("bad", [None, "closed", "firmware", "save"])
def test_calibration_inspection_does_not_create_sample(bench, monkeypatch, tmp_path, bad):
    import json
    from struct import pack

    from voltlab.acquisition.calibration import converter_fields
    from voltlab.acquisition.checks import converters

    api, _ = bench
    calls = []

    def fake(p, *, trace):
        assert p["port"] == "COM8" and p["confirmed"] is True and p["baud"] == 115200
        phase = "firmware" if p.get("firmware") else "adc"
        calls.append(phase)
        trace.update(closed=bad != "closed", frames=[dict(tx=s, rx=s) for s in ("55", "AA")])
        if phase == "firmware":
            trace["firmware"] = dict(
                version="22.02", revision="2022-10-11", received=25 if bad == "firmware" else 26
            )
        else:
            assert p["adc"] is True
            trace["frames"] *= 2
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
            trace["adc"] = converter_fields(raw[:4], raw)

    monkeypatch.setattr(converters, "probe", fake)
    args = dict(port="COM8", confirmed=True)
    for extra in (dict(calibration=1), dict(internal={}), dict(port="COM2"), dict(confirmed=1)):
        assert not api.call("instrumentCalibration", dict(args, **extra))["ok"]
    assert not calls
    if bad == "save":
        (tmp_path / "诊断").write_text("file")
    reply = api.call("instrumentCalibration", args)
    assert not api._capture.pending and not api._items and not list(tmp_path.glob("*.vlt"))
    if bad in ("closed", "firmware"):
        assert not reply["ok"] and calls == ["firmware"]
        return
    assert calls == ["firmware", "adc"] and reply["ok"]
    data = reply["value"]
    assert data["comparison"]["relative_pct"] == pytest.approx(2.4)
    if bad == "save":
        assert data["path"] == ""
    else:
        (file,) = (tmp_path / "诊断").glob("*.calibration.json")
        assert data.pop("path") == str(file)
        assert json.loads(file.read_text(encoding="utf8")) == data


@pytest.mark.parametrize("case", [None, "clip", "offset", "deviation", "transport", "save"])
def test_inspect_first_range_is_separate_from_sample_data(bench, monkeypatch, tmp_path, case):
    import json

    from tools.check_desktop import simulated_sensitivity
    from voltlab.acquisition.checks import offsets

    api, _ = bench
    calls = []

    def run(port, *, confirmed, trace, low_pair):
        assert low_pair is True
        calls.append(port)
        if case == "transport":
            trace["exit_sequence"] = "pending"
            raise IOError("短读")
        return simulated_sensitivity(port, confirmed=confirmed, trace=trace, case=case)

    monkeypatch.setattr(offsets, "check", run)
    args = dict(port="COM8", confirmed=True)
    for extra in (
        dict(low_pair=False),
        dict(internal={}),
        dict(port="COM2"),
        dict(confirmed=1),
        dict(steps=[3]),
        dict(level=-0.4),
    ):
        assert not api.call("instrumentSensitivity", dict(args, **extra))["ok"]
    assert not calls
    if case == "save":
        (tmp_path / "诊断").write_text("file")
    reply = api.call("instrumentSensitivity", args)
    assert (
        calls == ["COM8"]
        and not api._capture.pending
        and not api._items
        and not list(tmp_path.glob("*.vlt"))
    )
    if case == "transport":
        assert not reply["ok"] and "退出未确认" in reply["error"]
        return
    info = reply["value"]
    assert info["sensitivity"]["passed"] == (case in (None, "save"))
    assert info["offsets"]["passed"] == (case != "offset")
    if case == "save":
        assert info["path"] == ""
    else:
        (file,) = (tmp_path / "诊断").glob("*.sensitivity.json")
        assert info.pop("path") == str(file)
        assert json.loads(file.read_text(encoding="utf8")) == info


@pytest.mark.parametrize("case", [None, "sign", "zero", "offset", "resistance"])
def test_signed_resistor_start_proof_saved_without_mixing_points(bench, monkeypatch, tmp_path, case):
    from tests.acquisition.test_resistor import _prepare, step
    from voltlab.acquisition import dummy
    from voltlab.workflow.prefix import quality_notes, visible_name

    settings = step()
    plan = dummy.resolve(settings)
    _, _, peer, _, _, frames = _prepare(monkeypatch, settings, case)
    api, _ = bench
    call(
        api,
        "instrumentStart",
        dict(PAYLOAD, interval=plan.interval, points=plan.count, internal=settings),
    )
    run = api._session
    run.thread.join(4)
    info = call(api, "poll")
    assert not peer.steps
    if case:
        assert info["points"] == 0 and not list(tmp_path.glob("*.vlt"))
        record = info["capture"]["diagnostic"]
        assert (
            record["失败环节"]
            == {
                "offset": "自检零偏超限",
                "sign": "内阻响应方向异常",
                "resistance": "内阻估算超限",
                "zero": "采集档零点超限",
            }[case]
        )
        check = record["启动检查"]
        assert not check["passed"] and len(check["offsets"]) == 7
        assert record["端口关闭"] == "已确认" and record["退出指令"] == "已发送"
        return
    assert info["state"] == "complete" and info["points"] == len(frames)
    items, _, _ = sessions.load(run.path)
    label = items[0][0]
    assert label.metadata["启动检查"]["passed"] and label.metadata["有效点数"] == len(frames)
    partial = visible_name(label, 3, bookmark=True)
    assert partial.metadata["启动检查"] == label.metadata["启动检查"]
    assert "退出序列" not in partial.metadata
    assert any("1000.0 Ω" in note for note in quality_notes(partial))


@pytest.mark.parametrize(
    "before,tail,complete", [(0, 0, False), (0, 1, False), (3, 2, False), (3, 9, True)]
)
def test_stop_request_and_late_frames_are_distinct(bench, monkeypatch, before, tail, complete):
    from voltlab.workflow.prefix import quality_notes

    api, args = bench
    first = threading.Event()

    def driver(port, *, trace, ready, received, cancel, **kw):
        trace.update(firmware=dict(version="22.02"), exit_sequence="pending")
        ready(SPEC)
        for i in range(before):
            received(((32768 + i) * 40000).to_bytes(4, "little"), i * 0.1)
        args["ready"].set()
        assert args["release"].wait(3) and cancel()
        for i in range(before, before + tail):
            received(((32768 + i) * 40000).to_bytes(4, "little"), i * 0.1)
            first.set()
        trace.update(
            closed=True,
            exit_sequence="sent",
            stop=dict(marker_bytes=11),
            series=dict(state="complete" if complete else "cancelled"),
        )

    monkeypatch.setattr(ocpt_run, "acquire", driver)
    call(api, "instrumentStart", PAYLOAD)
    run = api._session
    assert args["ready"].wait(2)
    if before:
        mark = call(api, "pin", dict(note="before stop"))
    run.request_stop()
    args["release"].set()
    if tail:
        assert first.wait(2)
    result = call(api, "end", dict(record=run.path.name))
    assert result["capture"]["stopAt"] == before
    assert result["capture"]["afterStop"] == tail
    assert result["points"] == before + tail
    assert result["state"] == ("complete" if complete else "stopped")
    if not (before + tail):
        assert not run.path.exists()
        return
    name = sessions.load(run.path, single_input=True)[0][0][0]
    assert name.metadata["请求停止时已收点数"] == before
    assert name.metadata["停止后收齐点数"] == tail
    assert name.metadata["停止通信"]["marker_bytes"] == 11
    assert any(f"收尾补收 {tail} 点" in s for s in quality_notes(name))
    if before:
        point = sessions.load(run.path, mark, cut=True)[0][0][0]
        assert not {"请求停止时已收点数", "停止后收齐点数", "停止通信", "退出序列"}.intersection(
            point.metadata
        )
        assert not any("收尾补收" in s for s in quality_notes(point))
