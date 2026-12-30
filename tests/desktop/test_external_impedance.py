"""Actual external editor/USB byte transactions, synthetic reply frames only."""

from contextlib import contextmanager
from threading import Event

import numpy as np
import pytest

from tests.acquisition.test_frequency import CAL, FW, RATIO, TEST, waveform
from tests.acquisition.test_spectral import COEFF, SECOND, point
from tests.desktop.test_planned_capture import call, plan
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660, dummy, external_impedance
from voltlab.acquisition.checks import spectral
from voltlab.acquisition.decoders.fft_adc import target
from voltlab.acquisition.ocpt_run import _packet
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.workflow import sessions
from voltlab.workflow.instrument import InstrumentStream

SCOPE = "external-we1-only"
PORT = "COM8"
BASELINE = [_packet(1), _packet(93, 0), _packet(94, 0), _packet(95, 0), _packet(92, 1), _packet(91, 1)]


def nominal_load(frequency):
    # Photographed WE1 nominal passive network, not a measured calibration.
    return 100 + 1/(1/1000 + 2j*np.pi*frequency*100e-6)


def we1_waveform(spec, index):
    tone = spec.tone(index)
    w = spec.window(index)
    f, dt, div, s, a = w.settings[0]
    n = w.n
    c = target("IMP", n, f, dt)[0]
    phase = 2 * np.pi * c * np.arange(n) / n
    z = nominal_load(f)

    def block(signal, zero, gain):
        counts = np.rint((32768 + (signal*gain+zero)*32768/w.full_scale)*div).astype("<u4")
        return counts.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()

    i = block(-.005/abs(z)/s*np.sin(phase-np.angle(z)), w.adc_zero, w.adc_gain)
    v = block(.005*a*np.sin(phase), w.second_zero, w.second_gain)
    if tone.interleaved:
        return b"".join(i[j:j+3]+v[j:j+3] for j in range(0,len(i),3))
    return i+v


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: [PORT])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    monkeypatch.setattr(chi660.serial, "Serial", lambda *a, **k: pytest.fail("No real COM access"))
    obj = Api()
    yield obj
    obj._shutdown()


def setup_peer(monkeypatch, check, frames, *, stop_after=None, bad_start=False, bad_frame=False):
    # Independent wire fixture: the vendor 21.02 replay observed index 21
    # for Sweep and 19 for the shared Check prefix. Do not use external_setup
    # to build this expected sequence.
    tx = [(p, b"") for p in BASELINE]
    setup = check.setup(RATIO)
    idx = 21 if check.method == "IMP" else 19
    route = bytes.fromhex("02000000")
    assert route == _packet(2)
    for i, (cmd, _) in enumerate(setup):
        if i == idx:
            tx.append((route, b""))
        if cmd == dummy.CHECK:
            tx.append((cmd, TEST if not bad_start else (33000*50000).to_bytes(4, "little")))
            if bad_start:
                break
        else:
            tx.append((cmd, b""))
    n = 0
    if not bad_start:
        for i, x in enumerate(check.positions()):
            if stop_after is not None and i == stop_after:
                break
            frame = frames[i]
            for cmd, _ in check.steps(i, x, RATIO):
                raw = b""
                if cmd[:2] in (b"c\0", b"d\0"):
                    if check.method == "IMP":
                        raw = frame
                    elif cmd[28:30] == b"\0\0":
                        raw = frame[:8]
                    else:
                        raw = frame[8:]
                tx.append((cmd, raw))
            n += 1
            if bad_frame:
                break
    tx.extend((p, b"") for p, _ in check.finish(n))
    peer = Replies([(b"\x55\xaa" + cmd, raw) for cmd, raw in tx])
    @contextmanager
    def simulated(port, *, confirmed, trace: dict):
        assert port == PORT and confirmed is True
        trace["firmware"] = FW
        link = chi660.Link(peer, trace)
        link.read_calibration = lambda: (RATIO, CAL if check.method == "IMP" else [COEFF, None, SECOND])
        link.profile = lambda: 0
        try:
            yield link
        finally:
            trace["closed"] = True

    monkeypatch.setattr(external_impedance, "isolated", simulated)
    return peer


def review(api, method, **fields):
    row = plan(method)
    row["fields"].update(fields)
    assert SCOPE in call(api, "instrumentPlanTargets", {"method": method})
    return call(api, "instrumentPlanReview", {"row": row, "scope": SCOPE})


def start(api, offer):
    return call(api, "instrumentPlanStart", dict(token=offer["token"], port=PORT, confirmed=True,
                paper={}, scope=SCOPE, acceptNativeFrequencyGrid=offer["row"]["tech"] == "eis"))


@pytest.mark.parametrize("method,fields,cut", [
    ("eis", dict(low="100", high="1000", ppd="5"), None),
    ("eis", dict(low="100", high="1000", ppd="10"), 1),
    ("eis", dict(low="8000", high="13000", ppd="10"), None),
    ("eis", dict(low="250", high="850", ppd="7", amp="2"), None),
    ("eis", dict(low="1680", high="7350", ppd="7", amp="2"), None),
    ("eis", dict(low="4200", high="9800", ppd="15", amp="2"), 2),
    ("eis", dict(low="68000", high="73000", ppd="100"), None),
    ("impe", dict(si="5"), None),
    ("impe", dict(si="2", ei="0.01", ef="-0.01"), 2),
])
def test_real_editor_external_impedance_byte_path(api, monkeypatch, tmp_path, method, fields, cut):
    offer = review(api, method, **fields)
    c = external_impedance.resolve(offer["program"]["externalImpedance"])
    assert offer["token"] != api._capture.we1_review[0]
    if method == "eis":
        assert offer["frequencyHz"] == list(c.positions())
    spec = c.from_adc(CAL, external=True) if method == "eis" else c.channel(COEFF, SECOND, external=True)
    frames = [we1_waveform(spec, i+1) if method == "eis" else point(c, 0.06) for i in range(c.count)]
    wire = setup_peer(monkeypatch, c, frames, stop_after=cut)
    relay_settle = []
    monkeypatch.setattr(spectral, "sleep", relay_settle.append)
    if cut:
        hit, release = Event(), Event()
        original = InstrumentStream._sample

        def sample(self, raw, elapsed):
            original(self, raw, elapsed)
            if self.count == cut:
                hit.set()
                assert release.wait(5)

        monkeypatch.setattr(InstrumentStream, "_sample", sample)
    try:
        started = start(api, offer)
        run = api._session
        if cut:
            assert hit.wait(5), run.error
            if cut > 1:
                # Simulate frontend analysis payload that lacks the immutable
                # capture audit. Saving/reopening must retain it regardless.
                run.change(dict(mode="raw", paper={}, limit=100, basis="rhe", shift="3"), "draft")
            run.request_stop()
            release.set()
        run.thread.join(8)
        terminal = call(api, "poll")
        assert terminal["state"] == ("stopped" if cut else "complete"), terminal
        assert not wire.steps and wire.sent.count(_packet(2)) == 1
        assert relay_settle == [0.001, 0.001]
        assert terminal["points"] == (cut or c.count)
        assert run.trace["series"]["external"] is True and run.trace["series"]["isolated"] is False
        assert run.trace["exit_sequence"] == "sent" and run.trace["closed"]
        items, settings, state = sessions.load(tmp_path / started["record"], single_input=True)
        assert state == terminal["state"]
        assert settings["capture"]["origin"] == "we1-impedance"
        assert settings["basis"] == "original" and settings["shift"] == ""
        assert settings["plannedDeviceCheck"]["row"] == offer["row"]
        for name, data in items:
            assert name.metadata["内置电阻"] is False and name.metadata["外接阻抗"] is True
            assert name.metadata["核对的实验方案"]["row"] == offer["row"]
            assert name.metadata["外接切换证据"] == {"slot": 2, "wait_ms": 17}
            assert name.frames == tuple(frames[:cut or c.count])
            assert np.isfinite(data[1]).all() and np.isfinite(data[2]).all()
        if method == "eis":
            np.testing.assert_array_equal(items[0][1][3], offer["frequencyHz"][:cut])
            expected_z = nominal_load(np.asarray(offer["frequencyHz"][:cut]))
            np.testing.assert_allclose(items[0][1][1] - 1j*items[0][1][2], expected_z, atol=0.15)
        restored = call(api, "restore", started["record"])
        if cut == 1:
            assert restored["closed"] is True and restored["single"][0][0] == "频率 / Hz"
        else:
            assert restored[2] == state
        assert not api.call("instrumentPlanStart", dict(token=offer["token"], port=PORT,
                    confirmed=True, paper={}, scope=SCOPE, acceptNativeFrequencyGrid=method == "eis"))["ok"]
    finally:
        if cut:
            release.set()


def test_external_impedance_guards_before_open(api, monkeypatch):
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("must not enumerate"))
    row = plan("eis")
    for changes in (dict(low="0.1", high="1"), dict(amp="10"), dict(ei="0.1")):
        row["fields"] = dict(plan("eis")["fields"], **changes)
        assert not api.call("instrumentPlanReview", {"row": row, "scope": SCOPE})["ok"]
    offered = review(api, "eis", low="100", high="1000", ppd="5")
    assert not api.call("instrumentPlanStart", dict(token=offered["token"], port=PORT,
                        confirmed=True, paper={}, scope=SCOPE))["ok"]
    assert api._session is None
    assert api._capture.we1_review is None
    assert call(api, "instrumentPlanTargets", {"method": "impt"}) == [SCOPE]


@pytest.mark.parametrize("fault", ["startup", "current", "wrong-bin"])
def test_external_fault_no_invalid_point(api, monkeypatch, tmp_path, fault):
    offer = review(api, "eis", low="100", high="1000", ppd="5") if fault != "wrong-bin" else review(api, "impe")
    c = external_impedance.resolve(offer["program"]["externalImpedance"])
    if c.method == "IMP":
        spec = c.from_adc(CAL, external=True)
        raw = waveform(spec, 1)
        if fault == "current":
            raw = b"\x00"*3 + raw[3:]
    else:
        raw = point(c, bad=3)
    wire = setup_peer(monkeypatch, c, [raw], bad_start=fault == "startup", bad_frame=fault != "startup")
    start(api, offer)
    run = api._session
    run.thread.join(8)
    assert run.count == 0 and not run.path.exists()
    assert run.trace["exit_sequence"] == "sent" and not wire.steps
    assert bool(_packet(2) in wire.sent) is (fault != "startup")
    assert run.diagnostic and run.diagnostic["已收点数"] == 0
    if fault != "startup":
        assert run.diagnostic["拒绝的阻抗原码"]["raw"] == raw.hex()
