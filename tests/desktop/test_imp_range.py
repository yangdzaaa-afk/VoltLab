"""WE1 auto range must not leak any pilot or scout into the published sweep."""

import struct
from copy import deepcopy
from dataclasses import replace
from threading import Event

import numpy as np
import pytest

from tests.acquisition.test_frequency import CAL, RATIO
from tests.desktop import test_external_impedance as bench
from tools.verify.acquisition import we1_editor
from voltlab.acquisition import external_impedance
from voltlab.acquisition.checks import imp_range, spectral
from voltlab.acquisition.ocpt_run import _packet
from voltlab.workflow import external_impedance_record, sessions

api = bench.api


def auto_peer(api, monkeypatch, fault, case):
    offer = we1_editor.review(api, case)
    p = external_impedance.resolve(offer["program"]["externalImpedance"])
    spec = p.from_adc(CAL, external=True)
    assert p.automatic and p.amplitude_mv == 2
    frames = [bench.we1_waveform(spec, j + 1) for j in range(p.count)]
    stopped = fault == "stop"
    wire = bench.setup_peer(
        monkeypatch, replace(p, automatic=False), frames, stop_after=2 if stopped else None
    )
    start = next(i for i, (tx, _) in enumerate(wire.steps) if tx[2:] == p.tones[0].request(2)) - 6
    assert wire.steps[start][0][2:] == _packet(120, 4)
    extra = []
    center = round(32768 + spec.adc_zero * 32768 / 10)
    for code, delta in ((3, 70), (4, 700)):
        if fault == "limit":
            delta = 200
        test = struct.pack("<HHI", center + delta, center - delta, center * 1024)
        for tx, _ in imp_range.probe_steps(p, code, RATIO):
            extra.append((b"\x55\xaa" + tx, test if tx[0] == 100 else b""))
        if fault == "limit":
            break
    if fault != "limit":
        scout = frames[0] if fault != "short" else frames[0][:-3]
        extra.append((b"\x55\xaa" + p.tones[0].request(2), scout))
    if fault in ("limit", "short"):
        wire.steps[start:] = [(b"\x55\xaa" + tx, b"") for tx, _ in p.finish(1)]
    wire.steps[start:start] = extra
    return offer, wire, frames


@pytest.mark.parametrize("fault", [None, "stop", "limit", "short"])
@pytest.mark.parametrize("case", ["mid-auto", "custom-auto"])
def test_feedback_sweep(api, monkeypatch, fault, case):
    offer, wire, frames = auto_peer(api, monkeypatch, fault, case)
    hit, release = Event(), Event()
    if fault == "stop":
        sample = bench.InstrumentStream._sample

        def pause(self, raw, elapsed):
            sample(self, raw, elapsed)
            if self.count == 2:
                hit.set()
                assert release.wait(5)

        monkeypatch.setattr(bench.InstrumentStream, "_sample", pause)
    try:
        bench.start(api, offer)
        run = api._session
        if fault == "stop":
            assert hit.wait(5), run.error
            run.request_stop()
            release.set()
        run.thread.join(6)
        assert run.trace["closed"]
        if fault in ("limit", "short"):
            assert run.state == "error" and run.count == 0, run.error
            assert ("越限" if fault == "limit" else "6141 / 6144") in run.error, run.error
            if fault == "short":
                assert "退出未确认" in run.error and run.trace["exit_sequence"] != "sent"
            else:
                assert run.trace["exit_sequence"] == "sent"
            return
        assert not wire.steps and run.trace["exit_sequence"] == "sent", run.error
        items, settings, state = sessions.load(run.path, single_input=True)
        assert state == ("stopped" if fault else "complete"), run.error
        name, data = items[0]
        assert len(data[1]) == (2 if fault else len(frames))
        assert name.frames == tuple(frames[: len(data[1])])
        assert len(name.metadata["自动量程预读"]["pilots"]) == 2
        assert name.metadata["自动量程预读"]["scout"] == frames[0].hex()
        assert np.all(name.source["电流灵敏度 / (A V⁻¹)"] == imp_range.sensitivity(4))
        altered = deepcopy(items)
        altered[0][0].metadata["自动量程预读"]["pilots"].pop()
        with pytest.raises(ValueError, match="终点"):
            external_impedance_record.verify(altered, settings, state)
    finally:
        release.set()


def test_feedback_is_external_and_bounded():
    cfg = dict(method="IMP", low=100, high=1000, density=5, automatic=True, amplitude_mv=2)
    for change in (dict(automatic=1), dict(low=1), dict(high=5000), dict(amplitude_mv=3)):
        with pytest.raises(ValueError):
            external_impedance.resolve(dict(cfg, **change))
    p = external_impedance.resolve(cfg)
    with pytest.raises(ValueError):
        list(p.steps(0, 0, 1.0))
    spec = p.from_adc(CAL, external=True)
    with pytest.raises(ValueError):
        imp_range.advance(spec, 3, b"", 1, spectral.LIMIT)
    with pytest.raises(ValueError):
        imp_range.advance(spec, 3, struct.pack("<HHI", 123, 456, 0), 1, spectral.LIMIT)
