"""One durable sweep supports Nyquist and Bode, even through an ADC range change."""

import numpy as np
import pytest

from tests.acquisition.test_frequency import CAL, FW, RATIO, settings, waveform
from voltlab.acquisition import dummy
from voltlab.workflow import sessions
from voltlab.workflow.instrument import ARRIVAL
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.prefix import quality_notes
from voltlab.workflow.storage import project

from . import test_instrument
from .test_instrument import PAYLOAD, call

bench = test_instrument.bench


@pytest.mark.parametrize("count", [1, 2, 3])
@pytest.mark.parametrize("mode", ["raw", "bode", "phase", "negative"])
def test_imp_records(bench, monkeypatch, count, mode, tmp_path):
    api, _ = bench
    internal = settings(dummy.frequency.BANDS[3])
    plan = dummy.resolve(internal)
    spec = plan.from_adc(CAL)
    raw = tuple(waveform(spec, i + 1) for i in range(count))
    times = [2.134 * (i + 1) for i in range(count)]

    def driver(port, *, trace, ready, received, **kw):
        trace.update(firmware=FW, dac=plan.verification(RATIO))
        ready(spec)
        for i, frame in enumerate(raw):
            received(frame, times[i])
            if i == 1:
                stream = api._session
                items, _, state = sessions.load(stream.path)
                assert state == "incomplete" and items[0][0].frames == raw[:2]
                stream.change(stream.settings, "过量程切换前")
        trace.update(
            closed=True,
            exit_sequence="sent",
            series=dict(state="complete" if count == plan.count else "cancelled"),
        )

    monkeypatch.setattr(dummy, "acquire", driver)
    start = call(
        api,
        "instrumentStart",
        dict(PAYLOAD, points=plan.count, interval=plan.interval, internal=internal, plotMode=mode),
    )
    run = api._session
    run.thread.join(5)
    data = call(api, "poll")
    assert data["points"] == count and not data["capture"]["issue"], data["capture"]
    assert data["capture"]["channels"] == 1 and data["capture"]["sampleBytes"] == spec.size
    restored = call(api, "restore", start["record"])
    if count == 1:
        cols = dict(restored["single"])
        assert cols["频率 / Hz"] == plan.tones[0].frequency
        assert cols["Z′ / Ω"] > 990 and cols["−Z″ / Ω"] < 0
        return
    items, opts, state = sessions.load(run.path)
    assert state == ("complete" if count == 3 else "stopped")
    assert opts["mode"] == mode and not opts.get("shift") and not opts.get("area")
    [(n, (kind, re, negim, f))] = items
    assert kind == "Z" and np.array_equal(f, list(plan.positions())[:count])
    assert n.frames == raw and np.array_equal(n.source[ARRIVAL], times)
    assert np.array_equal(n.source["两路 ADC 满标度 / V"], [2.5, 2.5, 10][:count])
    assert n.metadata["第二通道 2.5 V 档增益"] == CAL[3]["gain"]
    assert n.metadata["第一通道 10 V 档零点 / V"] == CAL[0]["zero"]
    assert "采样间隔 / s" not in n.metadata
    assert all(len(a) == count for a in n.source.values())
    assert any("第 3 点起" in m for m in quality_notes(n)) == (count == 3)
    [(mark, (_, _, _, before))], saved, _ = sessions.load(run.path, 1, True)
    assert saved["mode"] == mode and np.array_equal(before, f[:2]) and mark.frames == raw[:2]
    assert not any("第 3 点起" in m for m in quality_notes(mark))
    stats = prepare(items, dict(opts)).bench
    assert stats["frequency"] == f[-1] and stats["real"] == re[-1] and stats["imaginary"] == -negim[-1]
    assert stats["impedance"] == pytest.approx(1000, abs=0.05)
    assert stats["angle"] == n.source["相位 / °"][-1]
    proj = tmp_path / "imp.vlproj"
    project.write(proj, items, {})
    reopened, _ = project.read(proj)
    assert reopened[0][0].frames == raw and np.array_equal(reopened[0][1][-1], f)


def test_weak_signal_compares_only_the_visible_adc_range():
    from voltlab.data import TraceName
    from voltlab.workflow.prefix import visible_name

    n = TraceName("内置电阻")
    n.technique = "IMP"
    n.scan = None
    n.metadata = {"格式": "VoltLab USB", "内置电阻": True, "有效点数": 5}
    n.source = {
        "最大电压通道电压 / V": np.array([0.071, 0.072, 0.008, 0.7, 0.71]),
        "两路 ADC 满标度 / V": np.array([2.5, 2.5, 2.5, 10, 10]),
        "电压放大倍数": np.array([10, 10, 10, 100, 100]),
    }
    assert not any("建议复测" in s for s in quality_notes(visible_name(n, 2)))
    hints = [s for s in quality_notes(n) if "建议复测" in s]
    assert len(hints) == 1 and "第 3 点" in hints[0] and "11%" in hints[0]


@pytest.mark.parametrize(
    "band,count,at",
    [
        ((100, 1000, 10), 11, 3),
        ((100, 5000, 5), 4, 2),
        ((100, 5000, 5), 5, 4),
        ((100, 5000, 5), 9, 6),
        ((100, 80000, 10), 30, 21),
        ((1, 100, 5), 11, 6),
        ((0.1, 1, 5), 6, 3),
        ((0.1, 80000, 10), 32, 29),
        ((0.1, 80000, 10), 60, 51),
    ],
)
def test_variable_sweep(tmp_path, band, count, at):
    import sqlite3

    from voltlab.workflow.instrument import InstrumentStream
    from voltlab.workflow.storage import waveforms

    req = settings(band)
    p = dummy.resolve(req)
    spec = p.from_adc(CAL)
    raw = tuple(waveform(spec, i + 1) for i in range(count))

    def driver(port, *, trace, ready, received, **kw):
        trace.update(firmware=FW, dac=p.verification(RATIO))
        ready(spec)
        for i, frame in enumerate(raw):
            received(frame, 2 * (i + 1))
            if i + 1 == at:
                run.change(run.settings, "标记")
                [(n, _)], _, status = sessions.load(run.path)
                assert status == "incomplete" and n.frames == raw[:at]
        trace.update(
            closed=True,
            exit_sequence="sent",
            series=dict(state="complete" if count == p.count else "cancelled"),
        )

    run = InstrumentStream(
        port="COM3",
        confirmed=True,
        interval=p.interval,
        points=p.count,
        internal=req,
        settings={"mode": "phase"},
        driver=driver,
        folder=tmp_path,
        remote=True,
    )
    run._work()
    assert not run.error and not run.message, (run.error, run.message)
    items, _, state = sessions.load(run.path)
    assert state == ("stopped" if count < p.count else "complete")
    [(name, (_, re, negim, hz))] = items
    assert np.array_equal(hz, list(p.positions())[:count])
    assert np.array_equal(name.source["每路采样数"], [t.n for t in p.tones[:count]])
    assert np.array_equal(name.source["合成器频率 / Hz"], [t.synthesized for t in p.tones[:count]])
    assert np.array_equal(name.source["累积除数"], [t.divider for t in p.tones[:count]])
    assert name.frames == raw and np.all((re > 990) & (negim < 0))
    assert any("采集方式" in msg for msg in quality_notes(name)) == (
        len({t.n for t in p.tones[:count]}) > 1
    )
    if band[0] < 100:
        assert name.metadata["采样模式"].endswith("phase48")
        assert name.metadata["波形表编号"] == 212
        assert np.array_equal(
            name.source["累加周期数"], [t.cycles if t.integrated else 1 for t in p.tones[:count]]
        )
    if band[1] > 1000:
        assert name.metadata[waveforms.FIELD] == [t.size for t in p.tones]
        assert "累积除数" not in name.metadata
    elif band[0] < 100:
        assert name.metadata[waveforms.FIELD] == 50
        assert "累积除数" not in name.metadata
    else:
        assert name.metadata[waveforms.FIELD] == 6144 and name.metadata["累积除数"] == 5
    mark, _, _ = sessions.load(run.path, 1, True)
    assert mark[0][0].frames == raw[:at]
    for j, src in enumerate([items, mark]):
        proj = tmp_path / f"rebuilt-{j}.vlproj"
        project.write(proj, src, {})
        saved, _ = project.read(proj)
        assert saved[0][0].frames == src[0][0].frames
    if len(set(map(len, raw))) >= 2:
        # Valid digest and matching blob, but assigned to the wrong frame length.
        with sqlite3.connect(run.path) as db:
            db.execute(
                "update wave_index set hash=(select hash from wave_index where pos=0) where pos=?",
                (count - 1,),
            )
        db.close()
        with pytest.raises(ValueError, match="采样窗校验失败"):
            sessions.load(run.path, 1, True)


@pytest.mark.parametrize("value", [[], [0], [True], ["6144"], [3.0], [6144] * 10001, [131072] * 1025])
def test_reject_frame_width(value):
    from voltlab.workflow.storage import waveforms

    with pytest.raises(ValueError):
        waveforms.width({waveforms.FIELD: value})
