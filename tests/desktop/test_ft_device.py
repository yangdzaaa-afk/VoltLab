"""An internal FTACV run, distinct from the FTACV sample and file paths."""

from io import BytesIO
from threading import Event

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.acquisition.test_ft_boundary import ending
from tests.acquisition.test_ft_resistor import settings
from tests.acquisition.test_sensitivity import record
from voltlab.acquisition import dummy
from voltlab.acquisition.checks import ft_resistor as ft
from voltlab.data import ft_alignment
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare

from .test_instrument import call


@pytest.fixture
def bench(tmp_path, monkeypatch):
    monkeypatch.delenv("VOLTLAB_STATION", raising=False)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    go = Event()
    try:
        yield api, go
    finally:
        go.set()
        api._shutdown()


@pytest.mark.parametrize("end", ["stop", "loss", "full", "missing", "turn"])
def test_ftacv_saved_frames_and_bookmarks(bench, monkeypatch, end):
    api, go = bench
    pause = Event()
    cfg = settings()
    data = record()
    adc = data["rows"][0]
    plan = ft.calibrated(ft.resolve(cfg), 1.0, data["words"])
    count = plan.count if end in ("full", "turn") else 413
    raw = np.round(32768 + 164 * np.sin(np.arange(count) * 2 * np.pi / 128)).astype("<u2")
    if end == "turn":
        tail = ending(int(raw[-1]))
        raw = np.insert(raw, 4096, raw[4095])[:-1]
        tail["ft_turn"] = dummy.ft_boundary.inspect(plan, plan.channel(adc), "22.02", tail, raw.tolist())
    mid = 32768 * 50000
    check = dummy.resistor.assess(
        data["words"], [mid] * 7, [round(mid * 0.19), round(mid * 0.99)], mid, adc
    )
    assert check["passed"]

    def driver(port, *, confirmed, internal, interval, points, ready, received, trace, cancel):
        assert (
            port == "COM8"
            and confirmed
            and internal == cfg
            and (points, interval) == (plan.count, plan.interval)
        )
        trace.update(firmware=dict(version="22.02"), exit_sequence="pending")
        ready(plan.channel(adc))
        if end != "missing":
            trace.update(connection_check=check, dac=ft.verification(plan))
        for i, v in enumerate(raw):
            if i == 390:
                pause.set()
                assert go.wait(5)
            received(v.tobytes(), (i + 1) * interval)
        if end == "loss":
            raise IOError("模拟通信中断")
        assert cancel() == (end == "stop")
        trace.update(
            series=dict(state="cancelled" if cancel() else "complete"),
            closed=True,
            exit_sequence="sent",
            wave=dict(selected=100, verified=100, previous=0, replies=[0, 0]),
            stop=tail if end == "turn" else None,
        )

    monkeypatch.setattr(dummy, "acquire", driver)
    req = dict(
        port="COM8",
        confirmed=True,
        internal=cfg,
        points=plan.count,
        interval=plan.interval,
        options=dict(area="0.2", basis="rhe", ref=dict(kind="ag3", ph=10, temp=30), paper={"unit": "µA"}),
        plotMode="fourier",
        ftView="all",
    )
    assert not api.call("instrumentStart", dict(req, ftView="old1"))["ok"]
    assert not api.call("instrumentStart", dict(req, ftView="spectrum", ftMethod="joint"))["ok"]
    if end in ("full", "turn"):
        req["ftMethod"] = "joint"
    start = call(api, "instrumentStart", req)
    assert start["files"][0][5] == "internal" and start["files"][0][6]["bands"] == 6
    run = api._session
    if end == "missing":
        run.thread.join(3)
        assert "缺少本次内阻" in run.message and not run.path.exists()
        return
    assert pause.wait(4), run.message
    assert run.count == 390
    poll = call(api, "poll")
    assert poll["points"] == 384 and poll["frame"]
    assert sessions.load(run.path)[2] == "incomplete"
    mark = call(api, "pin", dict(note="三周期"))
    if end == "stop":
        run.request_stop()
    go.set()
    run.thread.join(12)
    assert not run.thread.is_alive()
    final = call(api, "end")
    assert final["points"] == count and final["library"]["ids"] == [0]
    assert final["state"] == ("complete" if end in ("full", "turn") else "stopped")
    assert ("模拟通信中断" in final["capture"]["issue"]) == (end == "loss")
    if end == "stop":
        assert final["capture"]["stopAt"] == 390 and final["capture"]["afterStop"] == 23
    items, opts, state = sessions.load(run.path)
    name, (_, x, y, _) = items[0]
    assert name.metadata["波形设置"] == ft.verification(plan)
    assert name.metadata["启动检查"] == check
    assert opts["area"] == "" and opts["shift"] == "" and "ref" not in opts
    assert opts["ftView"] == "all" and state == final["state"]
    assert np.array_equal(x, list(plan.coordinates())[:count])
    assert np.array_equal(name.source["原码字节 1–2 / LE"], raw)
    assert np.array_equal(y, [s.values[0] for _, s in plan.native.decode(raw.tobytes(), adc)])
    bookmark = sessions.load(run.path, mark, cut=True)[0][0]
    assert np.array_equal(bookmark[1][2], y[:384])
    assert "停止后收齐点数" not in bookmark[0].metadata
    opts.update(shift="0.421", area="0.23")
    result = prepare(items, opts)
    assert result[0] == ("DC bias (mV)", "Current amplitude (µA)")
    assert result.bench["cycles"] == count // 128 and result.bench["tail"] == count % 128
    assert "resistance" not in result.bench
    assert result.bench["fundamental"] == pytest.approx(5, abs=0.02)
    assert result[1].harmonics["potentialUnit"] == "mV"
    assert result[1].harmonics["remaining"] == count % 128
    assert result[1][0][1][0] == pytest.approx(1000 * np.mean(x[:128]))
    if end in ("full", "turn"):
        assert opts["ftMethod"] == "joint" and result.bench["fitted"]
        assert result.bench["fundamental"] == pytest.approx(result[1][0][2][-1])
        assert sessions.load(run.path, mark, cut=True)[1]["ftMethod"] == "joint"
    if end == "turn":
        assert final["library"]["files"][0][6]["turn"]
        assert not result.bench["aligned"]
        assert not ft_alignment.review(bookmark)
        assert "停止通信" not in bookmark[0].metadata
        verify_alignment(items, opts)
    spectrum = prepare(items, dict(opts, ftView="spectrum", ftMethod="fft"))
    assert spectrum[0][0] == "Frequency (Hz)"
    if end == "stop":
        wb = load_workbook(BytesIO(book(result, items, opts)), read_only=True)
        try:
            ws = wb["FTACV 周期分量"]
            assert "偏置 / V" in ws["D3"].value
            assert ws["D4"].value == pytest.approx(np.mean(x[:128]))
            assert ws["F1"].value == 29
        finally:
            wb.close()


@pytest.mark.parametrize("method", ["CA", "CC", "STEP", "CV", "LSV", "TAFEL"])
def test_fast_runs_flush_segment_boundaries_and_partial_batches(bench, monkeypatch, method):
    api, _ = bench
    if method == "STEP":
        cfg = dict(
            method=method, sample_ms=10, levels=[0, 5, -5, 0], durations_ms=[50, 60, 100, 40], cycles=2
        )
        stop = 19
        boundaries = [5, 11]
    elif method in dummy.STEPS:
        cfg = dict(method=method, width=15, hold_ms=500, segments=2, up=False)
        stop = 111
        boundaries = [100]
    else:
        cfg = dict(method=method, width=20, rate=100, up=False)
        stop = 19
        boundaries = []
    plan = dummy.resolve(cfg)
    spec = plan.channel(dict(zero=0.0, gain=1.0))
    seen = []

    def driver(port, *, ready, received, trace, **kw):
        trace.update(firmware=dict(version="22.02"))
        ready(spec)
        for n in range(stop):
            received(((32768 + n) * spec.divider).to_bytes(spec.size, "little"), n * plan.interval)
        trace.update(series=dict(state="cancelled"), closed=True, exit_sequence="sent")

    original = sessions.Recorder.write

    def write(self, *args, **kw):
        original(self, *args, **kw)
        seen.append(self.counts[0])

    monkeypatch.setattr(sessions.Recorder, "write", write)
    monkeypatch.setattr(dummy, "acquire", driver)
    call(
        api,
        "instrumentStart",
        dict(
            port="COM8",
            confirmed=True,
            internal=cfg,
            options=dict(area=""),
            interval=plan.interval,
            points=plan.count,
        ),
    )
    run = api._session
    run.thread.join(3)
    assert not run.thread.is_alive() and not run.error
    assert seen[-1] == stop and set(boundaries).issubset(seen)
    assert len(seen) < stop and max(np.diff([0] + seen)) <= run.batch_size
    name = sessions.load(run.path)[0][0][0]
    assert np.array_equal(name.source["原码字节 1–4 / LE"], (32768 + np.arange(stop)) * spec.divider)


def verify_alignment(items, opts):
    name, (_, x, y, _) = items[0]
    original = y.copy()
    aligned = dict(opts, ftAlignment="aligned")
    values, t = ft_alignment.signal(items[0], aligned)
    assert t.report["repeat_at"] == 4097 and y[4095] == y[4096]
    assert np.array_equal(values[:4096], y[:4096])
    assert np.array_equal(values[4096:-1], y[4097:])
    assert values[-1] == t.current == y[127]
    preview = prepare(items, aligned)
    assert preview.bench["aligned"] and "换向" in preview[2][0]
    assert np.ptp(preview[1][0][2]) < 1e-10
    assert np.array_equal(y, original)
    wb = load_workbook(BytesIO(book(preview, items, aligned)), read_only=True)
    try:
        sheet = wb["FTACV 换向核对"]
        rows = list(sheet.iter_rows(min_row=4100, values_only=True))
        assert rows[0][:2] == (4096, 4096) and rows[1][:2] == (4097, 4098)
        assert rows[-1][:2] == (8192, "结束标记前")
        assert rows[-1][4] == pytest.approx(t.current) and rows[-1][5] == t.report["tail"]
        assert "换向对齐" in wb["FTACV 周期分量"]["D2"].value
        assert "换向对齐" in wb["FTACV 联合拟合"]["I1"].value
    finally:
        wb.close()
    with pytest.raises(ValueError, match="原始顺序"):
        prepare(items, dict(aligned, ftView="old1", ftMethod="fft"))
    damaged = y.copy()
    damaged[10] += 1e-9
    assert not ft_alignment.review((name, ("E", x, damaged, None)))
    with pytest.raises(ValueError, match="无法核对"):
        prepare([(name, ("E", x, damaged, None))], aligned)
    saved = name.metadata["停止通信"].pop("ft_turn")
    assert not ft_alignment.review(items[0])
    name.metadata.update(接收状态="异常中断", 恢复提示="内置电阻读数后有额外字节，请核对")
    assert ft_alignment.review(items[0]).report == saved
    name.metadata["恢复提示"] = "串口异常"
    assert not ft_alignment.review(items[0])
