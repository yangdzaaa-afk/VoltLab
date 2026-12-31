"""Windows acceptance uses the same editor commands and VLT as the application."""

from threading import Event

import pytest

from tests.acquisition.test_frequency import CAL
from tests.acquisition.test_spectral import point
from tests.desktop.test_external_impedance import (
    PORT,
    setup_peer,
    start,
    we1_waveform,
)
from tests.desktop.test_external_impedance import api as fixture_api
from tools.verify.acquisition import we1_editor
from voltlab.acquisition import external_impedance
from voltlab.workflow import sessions

api = fixture_api


@pytest.mark.parametrize("case", we1_editor.CASES)
def test_checked_design(api, case):
    scope = (
        "we1-dummy-only"
        if case in ("ramp", "steps", "pulse-hmv", "pulse-hmv-reverse", "strip")
        else we1_editor.SCOPE
    )
    assert we1_editor.review(api, case)["scope"] == scope


@pytest.mark.parametrize("stop", [True, False])
@pytest.mark.parametrize("case", ["mid", "mid-rhe"])
def test_measured_editor(api, monkeypatch, tmp_path, stop, case):
    offer = we1_editor.review(api, case)
    c = external_impedance.resolve(offer["program"]["externalImpedance"])
    spec = c.from_adc(CAL, external=True)
    wire = setup_peer(
        monkeypatch,
        c,
        [we1_waveform(spec, j + 1) for j in range(c.count)],
        stop_after=3 if stop else None,
    )
    original = wire.read
    reading, polled = Event(), Event()
    api_call = we1_editor.call

    def tracked_call(api, command, **payload):
        if command == "pin":
            assert reading.wait(5)
        result = api_call(api, command, **payload)
        if command == "poll":
            polled.set()
        return result

    monkeypatch.setattr(we1_editor, "call", tracked_call)

    def read(n):
        if n > 8 and wire.sent.count(c.tones[2].request()) == 1:
            reading.set()
            assert polled.wait(5)
            if stop:
                assert api._session.stop.wait(5)
        return original(n)

    wire.read = read
    monkeypatch.setattr(we1_editor.link660, "candidates", lambda: [PORT])
    monkeypatch.setattr(we1_editor.link660, "require_idle", lambda: None)
    result = we1_editor.measure(api, case, PORT, stop, tmp_path)
    assert result["state"] == ("stopped" if stop else "complete")
    assert result["marked"] == 2 and result["frames"]
    assert result["points"] < 6 if stop else result["points"] == 6


@pytest.mark.parametrize(
    "case,slot,size", [("mid", 100, 6144), ("mixed", 99, 12288), ("bias", 99, 8), ("bias", 99, 12288)]
)
@pytest.mark.parametrize("fault", ["short", "extra"])
def test_unaligned_window_never_published(api, monkeypatch, tmp_path, case, slot, size, fault):
    offer = we1_editor.review(api, case)
    c = external_impedance.resolve(offer["program"]["externalImpedance"])
    if c.method == "IMP":
        spec = c.from_adc(CAL, external=True)
        raw = [we1_waveform(spec, i + 1) for i in range(c.count)]
    else:
        raw = [point(c, 0.06) for _ in range(c.count)]
    wire = setup_peer(monkeypatch, c, raw)
    idx = [i for i, (tx, rx) in enumerate(wire.steps) if tx[2] == slot and len(rx) == size][2]
    tx, rx = wire.steps[idx]
    extra = bytes(range(47))
    wire.steps[idx] = tx, rx[:-7] if fault == "short" else rx + extra
    start(api, offer)
    run = api._session
    run.thread.join(5)
    assert not run.thread.is_alive() and run.message and run.trace["exit_sequence"] == "pending"
    assert not run.trace["steps"][-1]["complete"] and len(run.trace["steps"]) == idx + 1
    items, _, state = sessions.load(run.path)
    assert state != "complete" and run.count == 2 and items[0][0].frames == tuple(raw[:2])
    bad = items[0][0].metadata["拒绝的阻抗原码"]
    assert bad["slot"] == slot and bad["index"] == 3 and bad["expected_bytes"] == size
    assert bad["partial"] is (fault == "short")
    assert bytes.fromhex(bad["raw"]) == (rx[:-7] if fault == "short" else rx)
    if c.method == "IMPE" and size > 8:
        assert bytes.fromhex(bad["pilot"]) == raw[2][:8]
    if fault == "extra":
        assert bad["extra_bytes"] == 47 and bytes.fromhex(bad["extra_prefix_hex"]) == extra[:32]


@pytest.mark.parametrize("phase", ["startup", "third", "finish"])
def test_echo_mismatch_never_sends_body_or_retries(api, monkeypatch, phase):
    offer = we1_editor.review(api, "mixed")
    plan = external_impedance.resolve(offer["program"]["externalImpedance"])
    spec = plan.from_adc(CAL, external=True)
    frames = [we1_waveform(spec, i + 1) for i in range(plan.count)]
    wire = setup_peer(monkeypatch, plan, frames)
    idx = {
        "startup": 0,
        "third": next(i + 2 for i, (tx, _) in enumerate(wire.steps) if tx[2:] == plan.tones[1].request()),
        "finish": len(wire.steps) - 1,
    }[phase]
    slot = wire.steps[idx][0][2]
    write = wire.write

    def corrupt(value):
        written = write(value)
        if len(wire.sent) == idx * 3 + 2:
            assert value == b"\xaa"
            wire.rx[:] = b"\x55"
        return written

    wire.write = corrupt
    start(api, offer)
    run = api._session
    run.thread.join(6)
    assert run.state == "error" and "退出未确认" in run.error and "。。" not in run.error
    assert run.trace["exit_sequence"] == "pending" and run.trace["closed"]
    assert len(wire.sent) == idx * 3 + 2
    if phase == "startup":
        assert not run.path.exists()
        md = run.diagnostic
    else:
        items, _, state = sessions.load(run.path)
        assert state == "incomplete"
        assert items[0][0].frames == tuple(frames[:2] if phase == "third" else frames)
        md = items[0][0].metadata
        assert md["退出序列"] == "未确认" and md["端口关闭"] is True
    failure = md["阻抗通信中断"]
    assert failure["step"] == idx + 1 and failure["slot"] == slot and not failure["body_started"]
    assert [(e["tx"], e["rx"]) for e in failure["echo"]] == [("55", "55"), ("AA", "55")]
    if phase == "third":
        assert slot == 117 and failure["previous_slot"] == 120


@pytest.mark.parametrize("case", ["mid", "bias"])
def test_complete_requires_start_and_exit_on_each_channel(api, monkeypatch, case):
    from copy import deepcopy

    from voltlab.acquisition import chi660
    from voltlab.acquisition.ocpt_run import _packet
    from voltlab.workflow import external_impedance_record

    offer = we1_editor.review(api, case)
    c = external_impedance.resolve(offer["program"]["externalImpedance"])
    raw = (
        [we1_waveform(c.from_adc(CAL, external=True), i + 1) for i in range(c.count)]
        if case == "mid"
        else [point(c, 0.06) for _ in range(c.count)]
    )
    setup_peer(monkeypatch, c, raw)
    delays = []
    request = chi660.Link.request

    def track(self, packet, **kwargs):
        if packet == _packet(120, 4):
            delays.append(kwargs["wait_ms"])
        return request(self, packet, **kwargs)

    monkeypatch.setattr(chi660.Link, "request", track)
    start(api, offer)
    run = api._session
    run.thread.join(6)
    items, settings, state = sessions.load(run.path)
    assert state == "complete"
    if case == "mid":
        assert delays[-c.count :] == [15] * c.count
    for field, value in [
        ("退出序列", "未确认"),
        ("端口关闭", False),
        ("阻抗通信中断", {}),
        ("拒绝的阻抗原码", {}),
        ("启动检查", dict(items[0][0].metadata["启动检查"], raw=10)),
    ]:
        bad = deepcopy(items)
        bad[-1][0].metadata[field] = value
        with pytest.raises(ValueError):
            external_impedance_record.verify(bad, settings, state)


def test_timed_bookmark_stops_at_last_selected_window(api, monkeypatch, tmp_path):
    from tests.desktop import test_impt_timed as clock
    from voltlab.workflow.instrument import InstrumentStream

    offer = clock.review(api, clock.design(1, 5))
    times = [1117, 1948, 2777, 3608, 4439, 5270]
    wire, raw = clock.peer(monkeypatch, offer, times)
    hit, release = Event(), Event()
    original = InstrumentStream._sample

    def sample(self, data, elapsed):
        original(self, data, elapsed)
        if self.count == 2:
            hit.set()
            assert release.wait(6)

    monkeypatch.setattr(InstrumentStream, "_sample", sample)
    result = clock.start(api, offer)
    try:
        assert hit.wait(6)
        mark = we1_editor.call(api, "pin", note="IMPT 前两个有效窗")
    finally:
        release.set()
    api._session.thread.join(6)
    assert not wire.steps
    path = tmp_path / result["record"]
    items, _, state = sessions.load(path, mark, cut=True)
    assert state == "bookmark" and len(items) == 3
    for name, _ in items:
        assert name.frames == (raw[0], raw[2])
        assert len(name.metadata["定时窗核查"]) == 3
        assert "定时结束" not in name.metadata and "退出序列" not in name.metadata
    full, _, state = sessions.load(path)
    assert state == "complete" and len(full[0][0].metadata["定时窗核查"]) == 6


@pytest.mark.parametrize("stop_in_handshake", [False, True])
def test_plot_deferred_until_finite_window_without_blocking_stop(api, monkeypatch, stop_in_handshake):
    offer = we1_editor.review(api, "mid")
    c = external_impedance.resolve(offer["program"]["externalImpedance"])
    raw = [we1_waveform(c.from_adc(CAL, external=True), i + 1) for i in range(c.count)]
    wire = setup_peer(monkeypatch, c, raw)
    handshake, reading, allow_send, allow_read = (Event() for _ in range(4))
    read = wire.read

    def pause(n):
        if n == 1 and len(wire.sent) >= 2 and wire.sent[-2] == c.tones[1].request() and wire.phase == 1:
            handshake.set()
            assert allow_send.wait(5)
        if n > 8 and wire.sent[-1] == c.tones[2].request():
            reading.set()
            assert allow_read.wait(5)
        return read(n)

    wire.read = pause
    start(api, offer)
    run = api._session
    try:
        assert handshake.wait(5)
        status = we1_editor.call(api, "poll")
        assert status["points"] == 2 and "frame" not in status and run.preview_deferred
        known = dict(points=2, revision=status["revision"])
        if stop_in_handshake:
            run.request_stop()
            wire.steps = wire.steps[:1] + [(b"\x55\xaa" + p, b"") for p, _ in c.finish(2)]
        allow_send.set()
        if not stop_in_handshake:
            assert reading.wait(5)
            poll = api.call("poll", known)
            assert poll["ok"] and poll["value"]["frame"] and not run.preview_deferred
    finally:
        allow_send.set()
        allow_read.set()
    run.thread.join(6)
    assert not wire.steps and not run.error
    terminal = api.call("poll", known)["value"]
    assert terminal["state"] == ("stopped" if stop_in_handshake else "complete")
    assert terminal["frame"] and not run.preview_deferred


def test_extra_after_control_preserved_separately_from_windows(api, monkeypatch):
    offer = we1_editor.review(api, "mixed")
    c = external_impedance.resolve(offer["program"]["externalImpedance"])
    raw = [we1_waveform(c.from_adc(CAL, external=True), i + 1) for i in range(c.count)]
    wire = setup_peer(monkeypatch, c, raw)
    i = next(i + 1 for i, (tx, _) in enumerate(wire.steps) if tx[2:] == c.tones[4].request())
    assert wire.steps[i][0][2] == 120
    wire.steps[i] = wire.steps[i][0], bytes(range(64))
    start(api, offer)
    run = api._session
    run.thread.join(6)
    assert run.state == "error" and run.trace["exit_sequence"] == "pending"
    assert len(wire.sent) == 3 * (i + 1)
    items, _, state = sessions.load(run.path)
    name = items[0][0]
    assert state == "incomplete" and name.frames == tuple(raw[:5])
    fault = name.metadata["阻抗通信中断"]
    assert fault["slot"] == 120 and fault["previous_slot"] == 100 and fault["body_started"]
    assert fault["extra_bytes"] == 64 and bytes.fromhex(fault["extra_prefix_hex"]) == bytes(range(32))
    assert "拒绝的阻抗原码" not in name.metadata


def test_record_readback_failure_never_publishes_success(api, monkeypatch):
    offer = we1_editor.review(api, "mid")
    c = external_impedance.resolve(offer["program"]["externalImpedance"])
    raw = [we1_waveform(c.from_adc(CAL, external=True), i + 1) for i in range(c.count)]
    setup_peer(monkeypatch, c, raw)
    load = sessions.load
    entered, release = Event(), Event()

    def fail_readback(path, *args, **kwargs):
        entered.set()
        assert release.wait(5)
        raise OSError("injected read failure")

    monkeypatch.setattr(sessions, "load", fail_readback)
    start(api, offer)
    run = api._session
    try:
        assert entered.wait(5)
        assert run.view()[1]["state"] == "running" and not run.accepting
    finally:
        release.set()
    run.thread.join(6)
    assert run.state == "error" and "回读失败" in run.error
    items, _, state = load(run.path)
    assert state == "incomplete" and items[0][0].frames == tuple(raw)


@pytest.mark.parametrize("case,sign,count", [("be", 1, 12), ("be-negative", -1, 12), ("charge", 1, 23)])
def test_charge_cutoff_acceptance_tool_uses_live_marks_and_complete_raw_record(
    api, monkeypatch, tmp_path, case, sign, count
):
    from tests.desktop import test_be_endpoint, test_it_charge_endpoint
    from voltlab.desktop.controllers import capture

    probe = test_it_charge_endpoint if case == "charge" else test_be_endpoint
    wire, _ = probe.wirepoints(monkeypatch, we1_editor.design(case), [sign * 4.5e-6] * count)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "require_idle", lambda: None)
    read = wire.read
    call = we1_editor.call
    polled = Event()

    def live(api, command, **kwargs):
        status = call(api, command, **kwargs)
        if command == "poll" and status.get("frame"):
            polled.set()
        return status

    def wait_for_frame(n):
        if wire.started and len(wire.rx) <= (count - 4) * 4 and not polled.is_set():
            assert polled.wait(5)
        return read(n)

    monkeypatch.setattr(we1_editor, "call", live)
    wire.read = wait_for_frame
    result = we1_editor.measure(api, case, "COM3", False, tmp_path)
    assert result["state"] == "complete" and result["points"] == count
    assert 2 <= result["marked"] < count and not wire.steps


@pytest.mark.parametrize(
    "case",
    ["bias-2mv", "time-2mv", "spaced-2mv", "bias-rhe", "time-rhe", "bias-frequency", "time-frequency"],
)
def test_explicit_lower_excitation_preserves_limits_and_roundtrips(api, monkeypatch, case):
    from copy import deepcopy

    from tests.desktop import test_impt_timed as clock
    from voltlab.workflow import external_impedance_record

    q = we1_editor.review(api, case)
    config = q["program"]["externalImpedance"]
    c = external_impedance.resolve(config)
    assert c.amplitude_mv == config["amplitude_mv"] == 2
    if c.method == "IMPE":
        wire = setup_peer(monkeypatch, c, [point(c, 0.06, external=True) for _ in range(c.count)])
        start(api, q)
    else:
        times = [2917, 5548, 8179] if case.startswith("time-") else [2917, 5546, 8177, 10806, 13435]
        wire, _ = clock.peer(monkeypatch, q, times)
        clock.start(api, q)
    run = api._session
    run.thread.join(6)
    assert run.state == "complete", run.error
    requests = [packet for packet in wire.sent if packet[:2] == b"\x63\x00"]
    assert requests and all(packet[14:16] == b"\x73\x00" for packet in requests)
    items, settings, state = sessions.load(run.path)
    assert len(items) == 3 and all(n.metadata["交流幅值 / mV"] == 2 for n, _ in items)
    bad = deepcopy(items)
    if case.endswith("-frequency"):
        hz, lo, hi, ticks = (2361, 12675, 0, 238) if c.method == "IMPE" else (8192, 11212, 2, 152)
        assert all(
            int.from_bytes(req[10:12], "little") == lo
            and int.from_bytes(req[12:14], "little") == hi
            and int.from_bytes(req[-6:-4], "little") == ticks
            for req in requests
        )
        assert q["sampleClockTicks"] == ticks
        assert q["synthesizedFrequencyHz"] == (lo + (hi << 14)) * 50000000 / 2**28
        for item, _ in items:
            assert item.metadata["频率 / Hz"] == hz
            assert item.metadata["合成频率 / Hz"] == q["synthesizedFrequencyHz"]
            assert item.metadata["采样时钟周期数"] == ticks
        bad[1][0].metadata["采样时钟周期数"] += 1
        with pytest.raises(ValueError, match="时钟"):
            external_impedance_record.verify(bad, settings, state)
        bad = deepcopy(items)
    if case.endswith("-rhe"):
        assert c.mv == (8 if case == "bias-rhe" else 6)
        assert settings["plannedDeviceCheck"]["coordinateAudit"]["referenceOffsetV"] == 0.3
        if case == "bias-rhe":
            assert list(items[2][1][1]) == list(c.positions())
        bad[1][0].metadata["直流电位字"][0][0] += 1
        with pytest.raises(ValueError, match="直流电位字"):
            external_impedance_record.verify(bad, settings, state)
        bad = deepcopy(items)
    bad[2][0].metadata["交流幅值 / mV"] = 5
    with pytest.raises(ValueError, match="幅值"):
        external_impedance_record.verify(bad, settings, state)
    spec = run.spec
    with pytest.raises(IOError, match="峰峰值"):
        spec.pilot(bytes.fromhex("2389ff76b1cf0004"))


def test_physical_bias_grid_is_independent_of_fixture_and_keeps_fractional_mv(api):
    from voltlab.acquisition.checks import dac
    from voltlab.experiments.native_program import describe

    row = we1_editor.design("bias-rhe")
    row["fields"].update(ei=".293655", ef=".305", si="1.75")
    q = we1_editor.call(api, "instrumentPlanReview", row=row, scope=we1_editor.SCOPE)
    cfg = q["program"]["externalImpedance"]
    c = external_impedance.resolve(cfg)
    assert c.mv == -6.345 and c.step_mv == 1.75 and c.count == 7
    preview = describe(row, coeff=dict(ratio=1.0))
    assert preview["dcWords"] == [dac.bias(v, 1.0)[0] for v in c.positions()]
    assert preview["points"] == c.count and preview["dispatchable"] is False
    for changes in (
        dict(up=False),
        dict(step_mv=True),
        dict(end_mv=10.001),
        dict(start_mv=float("nan")),
        dict(start_mv=False),
        dict(step_mv=11),
    ):
        with pytest.raises(ValueError):
            external_impedance.resolve(dict(cfg, **changes))
    with pytest.raises(ValueError):
        external_impedance.resolve(cfg, 1, 6)
    row["fields"].update(ei=".1", ef=".6", si="10")
    assert describe(row)["points"] == 51
    assert not api.call("instrumentPlanReview", dict(row=row, scope=we1_editor.SCOPE))["ok"]
    row["fields"]["auto"] = "on"
    assert describe(row)["automatic"] and describe(row)["initialRangeCode"] == 4
    row["fields"]["sens"] = "1e-3"
    assert describe(row)["encoding"] == "unmapped"


@pytest.mark.parametrize("case", ["bias-range", "time-auto", "time-sensitive"])
def test_fixed_range_wire_and_native_per_window_selection(api, monkeypatch, case):
    import struct
    from copy import deepcopy

    from tests.desktop import test_impt_timed as clock
    from voltlab.experiments.native_program import describe
    from voltlab.workflow import external_impedance_record

    q = we1_editor.review(api, case)
    cfg = q["program"]["externalImpedance"]
    p = external_impedance.resolve(cfg)
    preview = describe(q["row"])
    if case == "bias-range":
        assert not p.automatic and p.range_code == 3
        raw = struct.pack("<HHI", 32834, 32702, 32768 * 2048) + point(p, 0.06, external=True)[8:]
        wire = setup_peer(monkeypatch, p, [raw] * p.count)
        start(api, q)
    else:
        if case == "time-auto":
            assert p.automatic and p.range_code == 4
        else:
            assert not p.automatic and p.range_code == 5 and p.amplitude_mv == 1
            assert preview["excitationWord"] == 57
        wire, _ = clock.peer(monkeypatch, q, [2917, 5548, 8179])
        clock.start(api, q)
    run = api._session
    run.thread.join(6)
    assert run.state == "complete", run.error
    items, settings, state = sessions.load(run.path)
    assert items[0][0].metadata["定频初始档"] == preview["initialRangeCode"] == p.range_code
    assert items[0][0].metadata["灵敏度 / (A/V)"] == p.sensitivity
    assert [r.hex() for r in wire.sent if r[0] in (120, 117)] == preview["rangeRequests"] * (
        len(items[0][0].frames) + 1 if p.automatic else 1
    )
    assert wire.sent.count(bytes.fromhex(preview["filterRequest"])) == len(items[0][0].frames) * 2
    bad = deepcopy(items)
    bad[2][0].metadata["灵敏度 / (A/V)"] *= 10
    with pytest.raises(ValueError, match="量程"):
        external_impedance_record.verify(bad, settings, state)


@pytest.mark.parametrize(
    "amp,word,coarse,gain",
    [
        ("1", 57, 0, 100),
        ("1.125", 65, 0, 100),
        ("10.6", 613, 0, 100),
        ("10.61", 614, 0, 10),
        ("99.9", 5784, 0, 10),
        ("100", 579, 1, 10),
        ("106.05", 614, 1, 10),
        ("106.1", 614, 1, 1),
        ("1500", 8685, 1, 1),
    ],
)
def test_native_excitation_mux_and_fixture_boundary(api, amp, word, coarse, gain):
    from voltlab.experiments.native_program import describe

    row = we1_editor.design("bias-frequency")
    row["fields"]["amp"] = amp
    r = describe(row)
    assert (r["excitationWord"], r["excitationScale"], r["voltageGain"]) == (word, coarse, gain)
    assert bytes.fromhex(r["voltageRequest"])[4::2] == bytes([0, int(gain == 100), int(gain >= 10)])
    q = api.call("instrumentPlanReview", dict(row=row, scope=we1_editor.SCOPE))
    assert q["ok"] is (float(amp) <= 5)
    if q["ok"]:
        p = external_impedance.resolve(q["value"]["program"]["externalImpedance"])
        assert p.amplitude_mv == float(amp)


def test_fixed_range_and_fixture_are_independent(api):
    from voltlab.experiments.native_program import describe

    for code, slot, band in ((3, 3, 2), (4, 4, 1), (5, 68, 1), (6, 69, 0)):
        row = we1_editor.design("bias-frequency")
        row["fields"]["sens"] = f"1e-{code}"
        d = describe(row)
        assert d["initialRangeCode"] == code and d["initialSensitivityAV"] == 10**-code
        assert [int.from_bytes(bytes.fromhex(s)[4:6], "little") for s in d["rangeRequests"]] == [
            slot,
            band,
        ]
        assert bytes.fromhex(d["filterRequest"])[6] == int(code == 3)
        q = api.call("instrumentPlanReview", dict(row=row, scope=we1_editor.SCOPE))
        assert q["ok"] is (code <= 4)
    base = we1_editor.review(api, "bias-frequency")["program"]["externalImpedance"]
    for patch in (
        dict(range_code=True),
        dict(range_code=3.0),
        dict(range_code=7),
        dict(automatic=1),
        dict(automatic=True, range_code=3),
    ):
        with pytest.raises(ValueError):
            external_impedance.resolve(dict(base, **patch))


def test_reduced_amplitude_is_opt_in_for_verified_we1_paths_only(api):
    from voltlab.acquisition import dummy

    q = we1_editor.review(api, "bias")
    old = q["program"]["externalImpedance"]
    assert "amplitude_mv" not in old
    c = external_impedance.resolve(old)
    assert c.amplitude_mv == 5
    assert [data[14:16] for data, _ in c.steps(0, -0.01, 1.0) if data[0] == 99] == [b"\x21\x01"] * 2
    small = dict(old, amplitude_mv=2)
    with pytest.raises(ValueError):
        dummy.resolve(small)
    for hz in (1001, 2007, 2361, 5000, 9999):
        assert external_impedance.resolve(dict(small, frequency=hz)).frequency == hz
    with pytest.raises(ValueError):
        dummy.resolve(dict(old, frequency=2361))
    reduced = dict(method="IMP", high=1000, low=100, density=5, amplitude_mv=2)
    assert external_impedance.resolve(reduced).amplitude_mv == 2
    with pytest.raises(ValueError):
        dummy.resolve(reduced)
    for bad in (
        dict(small, amplitude_mv=True),
        dict(small, amplitude_mv=0.99),
        dict(small, amplitude_mv=5.01),
        dict(small, frequency=1000),
        dict(small, frequency=10000),
        dict(small, frequency=2361.5),
        dict(small, frequency=True),
        dict(reduced, high=5000),
    ):
        with pytest.raises(ValueError):
            external_impedance.resolve(bad)


@pytest.mark.parametrize("ratio_hit", [True, False])
def test_ratio_before_live_frame_requires_raw_endpoint(api, monkeypatch, tmp_path, ratio_hit):
    from tests.desktop import test_be_endpoint
    from voltlab.desktop.controllers import capture

    case = "be-ratio"
    currents = [5e-6, 4e-6] if ratio_hit else [4.5e-6] * 12
    wire, _ = test_be_endpoint.wirepoints(monkeypatch, we1_editor.design(case), currents)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "require_idle", lambda: None)
    if not ratio_hit:
        with pytest.raises(ValueError, match="电流比未独立触发"):
            we1_editor.measure(api, case, "COM3", False, tmp_path)
        return
    result = we1_editor.measure(api, case, "COM3", False, tmp_path)
    assert result["state"] == "complete" and result["points"] == 2
    assert result["mark"] is result["marked"] is None and not result["frames"]
    assert 79 < result["ratio_pct"] < 81 and not wire.steps


@pytest.mark.parametrize("case", ["bias", "bias-2mv"])
def test_pilot_limit_does_not_automatically_reduce_amplitude(api, monkeypatch, case):
    q = we1_editor.review(api, case)
    plan = external_impedance.resolve(q["program"]["externalImpedance"])
    pilot = bytes.fromhex("2389ff76b1cf0004")
    wire = setup_peer(monkeypatch, plan, [pilot], bad_frame=True)
    pilot_index = next(i for i, (_, raw) in enumerate(wire.steps) if raw == pilot)
    # No next filter or full capture request is allowed after a rejected pilot.
    del wire.steps[pilot_index + 1 : -len(plan.finish(0))]
    start(api, q)
    run = api._session
    run.thread.join(6)
    assert run.count == 0 and "峰峰值" in run.error
    assert ("选择 2 mV" in run.error) == (case == "bias")
    assert run.trace["exit_sequence"] == "sent" and not wire.steps
    assert run.diagnostic["拒绝的阻抗原码"]["pilot"] == pilot.hex()


@pytest.mark.parametrize("wrong_first_exit", [False, True])
def test_local_queue_requires_both_independent_receipts(monkeypatch, tmp_path, wrong_first_exit):
    from tests.desktop import test_it_charge_endpoint as probe
    from voltlab.desktop.controllers import capture

    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "require_idle", lambda: None)
    api = we1_editor.Api()
    call = we1_editor.call
    wires = []
    polled = Event()

    def test_call(a, command, **params):
        if command == "deviceQueueAdvance":
            i = len(wires)
            values = [0.0] * 6 if i else ([0.0] * 15 if wrong_first_exit else [-4.5e-6] * 9)
            wire, _ = probe.wirepoints(monkeypatch, we1_editor.design(we1_editor.QUEUE[i]), values)
            wires.append(wire)
            polled.clear()
            read = wire.read

            def wait_for_frame(n):
                if wire.started and len(wire.rx) <= (len(values) - 3) * 4 and not polled.is_set():
                    assert polled.wait(5)
                return read(n)

            wire.read = wait_for_frame
        status = call(a, command, **params)
        if command == "poll" and status.get("frame"):
            polled.set()
        return status

    monkeypatch.setattr(we1_editor, "call", test_call)
    try:
        if wrong_first_exit:
            with pytest.raises(ValueError, match="截止原因"):
                we1_editor.queue(api, "COM3", tmp_path)
            assert len(wires) == 1
            return
        result = we1_editor.queue(api, "COM3", tmp_path)
        assert len(wires) == 2 and all(not w.steps for w in wires)
        assert [r["points"] for r in result["records"]] == [9, 6]
    finally:
        api._shutdown()
    we1_editor.check_queue(tmp_path, result["key"], result["records"])


def test_guard_queue_preserves_twenty_words_and_no_second_launch(api, monkeypatch, tmp_path):
    from tests.desktop import test_be_endpoint
    from voltlab.desktop.controllers import capture

    monkeypatch.setattr(capture, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "require_idle", lambda: None)
    wire, _ = test_be_endpoint.wirepoints(monkeypatch, we1_editor.design("be-limit"), [4e-6] * 20)
    result = we1_editor.guard_queue(api, "COM3", tmp_path)
    assert result["state"] == "incomplete" and result["pending"]
    assert result["points"] == 20 and not wire.steps and wire.stops == 2


@pytest.mark.parametrize("case", we1_editor.STOP_AT)
def test_operator_stop_after_first_transition(api, monkeypatch, tmp_path, case):
    from tests.desktop import test_we1_plan
    from voltlab.desktop.controllers import capture
    from voltlab.experiments.operating_plan import compile_operating_plan

    monkeypatch.setattr(capture, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "require_idle", lambda: None)
    plan = compile_operating_plan(we1_editor.design(case))["operationalPlan"]
    wire, _, checked = test_we1_plan.substitute(monkeypatch, plan)
    n = we1_editor.STOP_AT[case]
    size = checked.channel(dict(test_we1_plan.COEFF, span=getattr(checked, "span", 10))).size
    idx = next(i for i, (pkt, _) in enumerate(wire.steps) if pkt[2:] == wire.launch)
    packet, data = wire.steps[idx]
    wire.steps[idx] = packet, data[: size * n]
    wire.fault = "stop"
    result = we1_editor.measure(api, case, "COM3", True, tmp_path)
    assert result["state"] == "stopped"
    if case == "hold-reverse":
        assert (result["points"], result["monitor"]) == (30, n - 30)
    else:
        assert result["points"] == n
    assert wire.stops == 2 and not wire.steps


def test_psa_phase_bookmark(api, monkeypatch, tmp_path):
    from tests.fixtures.we1 import saved_driver, simulate, synthetic
    from voltlab.acquisition import we1_check

    evidence = synthetic(simulate(monkeypatch), "PSA", False)
    ready, proceed = Event(), Event()
    monkeypatch.setattr(
        we1_check, "acquire", saved_driver(evidence, waiting=ready, proceed=proceed, target=PORT)
    )
    monkeypatch.setattr(we1_editor.link660, "candidates", lambda: [PORT])
    monkeypatch.setattr(we1_editor.link660, "require_idle", lambda: None)
    original = we1_editor.call

    def tracked(api, command, **payload):
        out = original(api, command, **payload)
        if command == "poll" and out.get("frame"):
            proceed.set()
        return out

    monkeypatch.setattr(we1_editor, "call", tracked)
    result = we1_editor.measure(api, "strip", PORT, False, tmp_path)
    assert result["monitor"] == len(evidence["series"]["monitor"]) and result["points"] == 8
    assert result["marked"] and result["planned"] is None


@pytest.mark.parametrize("case", ["pulse-hmv", "pulse-hmv-reverse"])
def test_hmv_requires_unused_rde_and_complete_run_before_io(case, tmp_path):
    args = ["--case", case, "--port", "COM3", "--we1-connected", "--output", str(tmp_path / "unused")]
    for extra in ([], ["--rde-disconnected", "--stop"]):
        with pytest.raises(SystemExit) as e:
            we1_editor.main(args + extra)
        assert e.value.code == 2 and not (tmp_path / "unused").exists()


@pytest.mark.parametrize("case", ["hmv-variable", "tafel-return"])
def test_edited_program_acceptance_uses_the_correct_record(api, monkeypatch, tmp_path, case):
    from tests.desktop import test_modulated_capture, test_passive_program
    from voltlab.acquisition import passive_program
    from voltlab.desktop.controllers import capture

    monkeypatch.setattr(capture, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(we1_editor.link660, "require_idle", lambda: None)
    stop = case == "tafel-return"
    if stop:
        monkeypatch.setitem(
            we1_editor.CASES, case, ("tafel", dict(ei=".014", ef="-.011", slow="2.5", segments="2"))
        )
        monkeypatch.setitem(we1_editor.STOP_AT, case, 29)
        offer = we1_editor.review(api, case)
        program = passive_program.resolve(offer["program"]["externalProgram"])
        wire, _ = test_passive_program.install_peer(monkeypatch, "tafel", program, "stop-return")
    else:
        row = test_modulated_capture.scenario("hmv")
        monkeypatch.setitem(we1_editor.CASES, case, ("hmv", row["fields"]))
        wire = test_modulated_capture.install_peer(monkeypatch, we1_editor.design(case))
        polled = Event()
        read, call = wire.read, we1_editor.call

        def wait_for_frame(size):
            if wire.started and wire.in_waiting == 22:
                assert polled.wait(6)
            return read(size)

        def tracked(a, cmd, **payload):
            result = call(a, cmd, **payload)
            if cmd == "poll" and result.get("frame"):
                polled.set()
            return result

        wire.read = wait_for_frame
        monkeypatch.setattr(we1_editor, "call", tracked)
    result = we1_editor.measure(api, case, "COM3", stop, tmp_path)
    assert not wire.steps and result["frames"] and result["marked"] >= 2
    assert (result["state"], result["points"], result["planned"]) == (
        ("stopped", 29, 50) if stop else ("complete", 5, 5)
    )
