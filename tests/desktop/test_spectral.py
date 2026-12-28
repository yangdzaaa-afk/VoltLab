"""The plot, marks, project and physical ADC windows must stay together."""

import sqlite3

import numpy as np
import pytest

from tests.acquisition.test_spectral import COEFF, DEFAULT, FW, RATIO, SECOND, TIMED, point
from voltlab.acquisition import dummy
from voltlab.workflow import sessions
from voltlab.workflow.instrument import ARRIVAL
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.storage import project

from . import test_instrument
from .test_instrument import PAYLOAD, call

bench = test_instrument.bench


def record(api, monkeypatch, request, count):
    plan = dummy.resolve(request)
    spec = plan.channel(COEFF, SECOND)
    raw = tuple(point(plan, angle=0.01 * i) for i in range(count))
    times = [2.175 * (i + 1) for i in range(count)]

    def driver(port, *, trace, received, ready, **kw):
        trace.update(firmware=FW, dac=plan.verification(RATIO))
        ready(spec)
        for i, frame in enumerate(raw):
            received(frame, times[i])
            if i == 1:
                # Durable storage already matches the visible prefix.
                items, _, state = sessions.load(api._session.path)
                assert state == "incomplete" and all(n.frames == raw[:2] for n, _ in items)
                api._session.change({}, "截取两点", channel=2)
        trace.update(
            closed=True,
            exit_sequence="sent",
            series=dict(state="complete" if count == plan.count else "cancelled"),
        )

    monkeypatch.setattr(dummy, "acquire", driver)
    payload = dict(PAYLOAD, internal=request, channel=1, points=plan.count, interval=plan.interval)
    start = call(api, "instrumentStart", payload)
    run = api._session
    run.thread.join(3)
    poll = call(api, "poll")
    assert poll["points"] == count and not poll["capture"]["issue"], poll["capture"]
    assert poll["capture"]["channels"] == 3 and poll["capture"]["sampleBytes"] == spec.size
    return call(api, "restore", start["record"]), run.path, raw, times


@pytest.mark.parametrize("request_plan", [TIMED, DEFAULT])
@pytest.mark.parametrize("count", [1, 3, 5])
def test_live_dual_windows(bench, monkeypatch, request_plan, count, tmp_path):
    api, _ = bench
    plan = dummy.resolve(request_plan)
    restored, path, raw, times = record(api, monkeypatch, request_plan, count)
    if count == 1:
        values = dict(restored["single"])
        assert all(k + " / Ω" in values for k in dummy.spectral.LABELS)
        assert ("设定电位 / V" if plan.method == "IMPE" else "采样时间 / s") in values
        return
    items, settings, state = sessions.load(path)
    assert state == ("complete" if count == plan.count else "stopped")
    assert len(items) == 3 and settings["capture"]["channel"] == 2
    assert prepare(items, dict(settings)).bench["channels"] == dummy.spectral.LABELS
    sub, _, _ = sessions.load(path, 1, True)
    assert all(n.frames == raw[:2] for n, _ in sub)
    expected = times if plan.method == "IMPT" else list(plan.positions())[:count]
    for j, (n, (k, x, y, _)) in enumerate(items):
        assert k == ("ZT" if plan.method == "IMPT" else "ZE")
        assert n.frames == raw and np.array_equal(n.source[ARRIVAL], times)
        assert np.array_equal(x, expected)
        assert "采样间隔 / s" not in n.metadata
        assert all(len(v) == count for v in n.source.values())
        result = prepare([items[j]], dict(settings))
        assert result[0][1] == ("|Z| (Ω)", "Z′ (Ω)", "Z″ (Ω)")[j]
        stats = result.bench
        assert stats["impedance"] == pytest.approx(1000, abs=0.01)
        assert stats["label"] == dummy.spectral.LABELS[j] and stats["last"] == y[-1]
        assert stats["angle"] == n.source["相位 / °"][-1]
    proj = tmp_path / "full.vlproj"
    project.write(proj, items, {})
    reopened, _ = project.read(proj)
    assert all(n.frames == raw for n, _ in reopened)
    with sqlite3.connect(proj) as db:
        assert db.execute("select count(*) from wave_data").fetchone()[0] == count
        db.execute("update wave_index set hash=zeroblob(32) where series=1 and pos=0")
    db.close()
    with pytest.raises(ValueError):
        project.read(proj)


@pytest.mark.parametrize(
    "damage",
    [
        "delete from wave_index where pos=0",
        "delete from wave_data",
        "update wave_data set raw=zeroblob(length(raw))",
    ],
)
def test_corrupt_waveform_even_after_mark(bench, monkeypatch, damage):
    api, _ = bench
    _, path, _, _ = record(api, monkeypatch, TIMED, 3)
    with sqlite3.connect(path) as db:
        db.execute(damage)
    db.close()
    with pytest.raises(ValueError, match="采样窗"):
        sessions.load(path, 1, True)
