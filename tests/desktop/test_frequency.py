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
