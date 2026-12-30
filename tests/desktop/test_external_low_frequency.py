"""Low-frequency external EIS; actual Link parser against native offline slot transcripts."""

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import numpy as np
import pytest

from tests.acquisition.test_frequency import CAL, FW, RATIO, TEST
from tests.desktop.test_external_impedance import (
    BASELINE,
    PORT,
    nominal_load,
    review,
    start,
    we1_waveform,
)
from tests.desktop.test_external_impedance import api as api
from tests.desktop.test_planned_capture import call
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660, dummy, external_impedance
from voltlab.acquisition.checks import frequency, lockin, spectral
from voltlab.acquisition.ocpt_run import _packet
from voltlab.workflow import sessions
from voltlab.workflow.instrument import InstrumentStream

REPLAY = Path(__file__).parents[1] / "fixtures" / "chi660e_external_low_frequency_replay.jsonl.txt"
REPLAY_SHA = "f9fb66aeba9144795dd72443a00e7e54e8d2db5d41876b3bd691101bcca83339"


def phase_frame(spec, index, *, i_amp=None, v_amp=None, zero_signal=False):
    tone = spec.tone(index)
    assert tone.integrated
    z = nominal_load(tone.frequency)
    amp = .005/abs(z)/spec.sensitivity
    if i_amp is not None:
        amp = i_amp
    a, b = -amp*np.cos(np.angle(z)), amp*np.sin(np.angle(z))
    def quarter(a, b, zero, gain):
        parts = (a+b, a-b, -a-b, -a+b)
        n = tone.divider*tone.cycles*tone.n//4
        return b"".join(round((32768+(v*gain+zero)*32768/10)*n).to_bytes(6, "little")
                        for v in parts)

    maxcode = min(12, int(np.ceil(amp*128/10)))
    current = quarter(a, b, spec.adc_zero, spec.adc_gain)
    if zero_signal:
        full = tone.divider*tone.cycles*tone.n//4
        current = (32768*full).to_bytes(6, "little")*4
    return (current
            + quarter(.5 if v_amp is None else v_amp, 0, spec.second_zero, spec.second_gain)
            + bytes((128+maxcode, 128-maxcode)))


def raw_window(spec, index):
    return phase_frame(spec, index) if spec.tone(index).integrated else we1_waveform(spec, index)


class Peer(Replies):
    """Independent expected packet order including finite table body transfers."""

    write_timeout = 0.11

    def __init__(self, plan, frames, *, cached, n=None, stale=False, expect_exit=True):
        self.tables = []
        self.body = False
        tx = [(cmd, b"") for cmd in BASELINE]
        # Native replay fixed index 24 in actual setup, independent of our new
        # driver helper. Native cache miss inserts 2 writes; production also
        # deliberately re-reads the wave ID before energizing external WE1.
        for i, (cmd, _) in enumerate(plan.setup(RATIO)):
            if i == 24:
                tx.append((_packet(2), b""))
            if cmd == dummy.CHECK:
                tx.append((cmd, TEST))
            elif cmd == lockin.WAVE_QUERY:
                tx.append((cmd, b"\xd4\0" if cached else b"\0\0"))
                if not cached:
                    for header, data in lockin.tables():
                        self.tables.append(data)
                        tx.append((header, b""))
                    tx.append((cmd, b"\0\0" if stale else b"\xd4\0"))
                    if stale:
                        break
            else:
                tx.append((cmd, b""))
        last = 0
        if not stale:
            for i, x in enumerate(plan.positions()):
                if n is not None and i >= n:
                    break
                for cmd, _ in plan.steps(i, x, RATIO):
                    tx.append((cmd, frames[i] if cmd[:2] in (b"5\0", b"c\0", b"d\0") else b""))
                last += 1
        if expect_exit:
            tx.extend((cmd, b"") for cmd, _ in plan.finish(last))
        super().__init__([(b"\x55\xaa"+cmd, reply) for cmd, reply in tx])

    def write(self, value):
        if self.body:
            assert self.write_timeout > len(value)/11520 and value == self.tables.pop(0)
            self.body = False
            self.rx += b"\0"
            return len(value)
        self.body = value.startswith(b"\x17\0")
        return super().write(value)


def substitute(monkeypatch, peer):
    @contextmanager
    def isolated(port, *, confirmed, trace):
        assert port == PORT and confirmed is True
        trace["firmware"] = FW
        link = chi660.Link(peer, trace)
        link.read_calibration = lambda: (RATIO, CAL)
        link.profile = lambda: 0
        try:
            yield link
        finally:
            trace["closed"] = True

    monkeypatch.setattr(external_impedance, "isolated", isolated)


def records():
    assert hashlib.sha256(REPLAY.read_bytes()).hexdigest() == REPLAY_SHA
    rows = [json.loads(line) for line in REPLAY.read_text().splitlines()]
    assert len(rows) == 6 and len({(tuple(r["band"]), r["cached"]) for r in rows}) == 6
    return rows


@pytest.mark.parametrize("native", records(), ids=lambda x: f'{x["band"]}-{x["cached"]}')
def test_external_low_full_native_sequence(api, monkeypatch, tmp_path, native):
    low, high, density = native["band"]
    offer = review(api, "eis", low=str(low), high=str(high), ppd=str(density))
    plan = external_impedance.resolve(offer["program"]["externalImpedance"])
    assert tuple(native["band"]) in frequency.EXTERNAL_LOW_BANDS
    assert native["route"] == "55aa02000000" and native["verified"] == plan.count
    assert native["index"] == (24 if native["cached"] else 26)
    assert native["all_slots"][native["index"]] == 2
    assert [native["index"], 1] in native["all_waits"]
    assert [native["index"]+1, 17] in native["all_waits"]
    assert [native["index"]+1, 1] in native["all_waits"]
    spec = plan.from_adc(CAL, external=True)
    frames = [raw_window(spec, i+1) for i in range(plan.count)]
    peer = Peer(plan, frames, cached=native["cached"])
    substitute(monkeypatch, peer)
    wait = []
    monkeypatch.setattr(spectral, "sleep", wait.append)
    started = start(api, offer)
    run = api._session
    run.thread.join(12)
    status = call(api, "poll")
    assert status["state"] == "complete" and status["points"] == native["verified"], status
    assert not peer.steps and not peer.tables and wait == [0.001, 0.001]
    native_slots = list(native["all_slots"])
    if not native["cached"]:
        native_slots.insert(22, 67)  # explicit post-upload ID recheck
    slots = [s["slot"] for s in run.trace["steps"]]
    assert slots == [int.from_bytes(cmd[:2], "little") for cmd in BASELINE] + native_slots
    sizes = [s.get("bytes", 0) for s in run.trace["steps"] if s["slot"] in (53, 99, 100)]
    assert sizes == [len(x) for x in frames]
    assert run.trace["exit_sequence"] == "sent" and run.trace["closed"] is True
    items, settings, state = sessions.load(tmp_path / started["record"], single_input=True)
    assert settings["capture"]["origin"] == "we1-impedance" and state == "complete"
    name, (_, re, negim, f) = items[0]
    assert name.frames == tuple(frames) and name.metadata["内置电阻"] is False
    assert name.metadata["外接切换证据"] == {"slot": 2, "wait_ms": 17}
    frequency.validate_wave(name.metadata["交流波形核对"])
    assert len(name.metadata["积分通信（步骤、首字节 ms、分段数、全程 ms）"]) == sum(t.integrated for t in plan.tones)
    np.testing.assert_array_equal(f, offer["frequencyHz"])
    np.testing.assert_allclose(re-1j*negim, nominal_load(f), atol=.15)
    assert call(api, "restore", started["record"])[2] == "complete"


@pytest.mark.parametrize("band,n", [((0.1,100,5),1), ((1,1000,5),7)])
def test_external_low_stop_prefix(api, monkeypatch, tmp_path, band, n):
    low, high, density = band
    offer = review(api, "eis", low=str(low), high=str(high), ppd=str(density))
    plan = external_impedance.resolve(offer["program"]["externalImpedance"])
    spec = plan.from_adc(CAL, external=True)
    frames = [raw_window(spec, i+1) for i in range(n)]
    peer = Peer(plan, frames, cached=True, n=n)
    substitute(monkeypatch, peer)
    hit, release = Event(), Event()
    normal = InstrumentStream._sample

    def sample(self, raw, elapsed):
        normal(self, raw, elapsed)
        if self.count == n:
            hit.set()
            assert release.wait(10)

    monkeypatch.setattr(InstrumentStream, "_sample", sample)
    try:
        started = start(api, offer)
        run = api._session
        assert hit.wait(10), run.error
        run.request_stop()
        release.set()
        run.thread.join(12)
        status = call(api, "poll")
        assert status["state"] == "stopped" and status["points"] == n, status
        assert not peer.steps and run.trace["exit_sequence"] == "sent" and run.trace["closed"]
        items, _, state = sessions.load(tmp_path / started["record"], single_input=True)
        assert state == "stopped" and items[0][0].frames == tuple(frames)
        assert items[0][0].metadata["交流波形核对"]["previous"] == 212
        restored = call(api, "restore", started["record"])
        if n == 1:
            assert restored["closed"] and restored["we1"]
        else:
            assert restored[2] == "stopped"
    finally:
        release.set()


@pytest.mark.parametrize("fault", ["wave", "current", "voltage", "zero"])
def test_low_preflight_and_rejected_window(api, monkeypatch, tmp_path, fault):
    offer = review(api, "eis", low="0.1", high="100", ppd="5")
    plan = external_impedance.resolve(offer["program"]["externalImpedance"])
    spec = plan.from_adc(CAL, external=True)
    if fault == "wave":
        peer = Peer(plan, [], cached=False, stale=True)
    else:
        frames = [raw_window(spec, 1), phase_frame(spec, 2,
            i_amp=1.2 if fault == "current" else None,
            v_amp=6.0 if fault == "voltage" else None,
            zero_signal=fault == "zero")]
        peer = Peer(plan, frames, cached=True, n=2)
    substitute(monkeypatch, peer)
    started = start(api, offer)
    run = api._session
    run.thread.join(12)
    assert not peer.steps and run.trace["exit_sequence"] == "sent"
    if fault == "wave":
        assert run.count == 0 and not run.path.exists() and _packet(2) not in peer.sent
        assert run.diagnostic["交流波形核对"]["verified"] == 0
    else:
        assert run.count == 1 and run.trace["series"]["state"] == "interrupted"
        items, _, state = sessions.load(tmp_path / started["record"], single_input=True)
        assert state == "incomplete" and run.state == "error" and items[0][0].frames == (frames[0],)
        assert items[0][0].metadata["拒绝的阻抗原码"]["raw"] == frames[1].hex()
        assert items[0][0].metadata["恢复提示"]


def test_unreplayed_low_band_and_density_remain_held(api):
    for band in [(0.1,1,5), (1,1000,10), (10,100,5)]:
        assert band not in frequency.EXTERNAL_LOW_BANDS
        with pytest.raises(ValueError):
            external_impedance.resolve(dict(method="IMP", low=band[0], high=band[1], density=band[2]))


def test_short_phase_window_keeps_valid_prefix_without_confirming_exit(api, monkeypatch, tmp_path):
    offer = review(api, "eis", low="0.1", high="100", ppd="5")
    plan = external_impedance.resolve(offer["program"]["externalImpedance"])
    spec = plan.from_adc(CAL, external=True)
    frames = [raw_window(spec, 1), raw_window(spec, 2)[:25]]
    peer = Peer(plan, frames, cached=True, n=2, expect_exit=False)
    substitute(monkeypatch, peer)
    clock = [0.0]
    monkeypatch.setattr(chi660, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(chi660, "sleep", lambda dt: clock.__setitem__(0, clock[0]+dt))
    started = start(api, offer)
    run = api._session
    run.thread.join(12)
    assert not peer.steps and run.count == 1
    assert run.trace["exit_sequence"] == "pending" and run.trace["closed"]
    assert run.trace["steps"][-1]["slot"] == 53
    assert run.trace["steps"][-1]["bytes"] == 25
    items, _, state = sessions.load(tmp_path / started["record"], single_input=True)
    meta = items[0][0].metadata
    assert state == "incomplete" and run.state == "error" and items[0][0].frames == (frames[0],)
    assert meta["端口关闭"] is True and meta["退出序列"] == "未确认"
    assert meta["拒绝的阻抗原码"] == dict(index=2, slot=53, partial=True,
        expected_bytes=50, raw=frames[1].hex())
    assert "退出未确认，请保持模拟电解池接线并现场核实工作站状态" in meta["恢复提示"]
    assert "请保持断开" not in meta["恢复提示"]
    status = call(api, "poll")
    assert "保持模拟电解池接线" in status["capture"]["issue"]


def test_editor_stops_in_second_phase_sum(api, monkeypatch, tmp_path):
    from tools.verify.acquisition import we1_editor

    offer = we1_editor.review(api, "low")
    plan = external_impedance.resolve(offer["program"]["externalImpedance"])
    spec = plan.from_adc(CAL, external=True)
    frames = [raw_window(spec, k) for k in range(1, 9)]
    peer = Peer(plan, frames, cached=True, n=8)
    substitute(monkeypatch, peer)
    monkeypatch.setattr(we1_editor.link660, "candidates", lambda: [PORT])
    polled = Event()
    original_call, original_read = we1_editor.call, peer.read

    def tracked(obj, key, **payload):
        result = original_call(obj, key, **payload)
        if key == "poll" and result.get("frame"):
            polled.set()
        return result

    def read(n):
        if n > 8 and api._session.count == 2:
            assert polled.wait(4)
        if n == 50 and api._session.count == 7:
            assert api._session.stop.wait(4)
        return original_read(n)

    monkeypatch.setattr(we1_editor, "call", tracked)
    peer.read = read
    result = we1_editor.measure(api, "low", PORT, True, tmp_path)
    assert result["points"] == 8 and result["state"] == "stopped"
    assert result["stopWindow"]["prior"] == 7 and result["stopWindow"]["slot"] == 53
