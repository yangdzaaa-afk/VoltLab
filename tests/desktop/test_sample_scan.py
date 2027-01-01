"""Windows sample review and recording with synthesized ADC windows, no hardware."""

import numpy as np
import pytest

from tests.desktop.test_sample_route import Replay, call, design
from voltlab.acquisition import dummy
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.workflow import sessions


def scan(tech, auto=False):
    row = design()
    row["tech"] = tech
    f = row["fields"] = {k: FIELDS[k][1] for k in METHODS[tech][1]}
    row["ref"]["offset"] = "0.300247"
    f.update(
        ei="0.25", v="5" if auto else "20", si="2", qt="0", sens="0.001", auto="on" if auto else "off"
    )
    f.update(dict(cl="3", pn="p", eh=".29", el=".15") if tech == "cv" else dict(ef=".05"))
    return row


def peer(row, fault, *, ratio_bytes=None):
    native, program, audit = sample_route.resolve(row)
    binding = Replay(row, "stop" if fault == "stop" else None)
    w = binding.wire
    if ratio_bytes is None:
        target = program["previewSetpointV"]
        assert (
            target == -0.0503 and abs(float(audit["operationalPlan"]["fields"]["ei"]) + 0.050247) < 1e-9
        )
    else:
        from tests.desktop.test_sample_route import Wire
        from voltlab.acquisition import chi660

        ratio = chi660.ratio_value(ratio_bytes)
        native = sample_route.adc(audit["operationalPlan"], ratio=ratio)
        target = sample_route.setpoint(native, program["method"], ratio)
        w = binding.wire = Wire(native, program["points"], fault)
        w.events = [(pkt, ratio_bytes if pkt == chi660.RATIO_QUERY else reply) for pkt, reply in w.events]
    w.events = [
        (
            pkt,
            round((32768 - target * 32768 / 10) * 50000).to_bytes(4, "little")
            if pkt == dummy.CHECK
            else reply,
        )
        for pkt, reply in w.events
    ]
    t = native.timing
    w.words = []
    for j in range(native.reads * t.count):
        level = 39500 if fault == "trip" and j == (6 if t.mode == 54 else 5) else 32768 + (j % 37)
        if t.mode in (42, 44, 45, 46, 54):
            width = {42: 2, 44: 4, 45: 5, 46: 5, 54: 4}[t.mode]
            lead = bytes([255 if fault == "tag" and j == 4 else 3 + j % 3]) if t.mode == 54 else b""
            second = bytes([255 if fault == "aux_tag" and j == 4 else 5]) if t.mode == 54 else b""
            word = lead + (level * t.low).to_bytes(width, "little")
            word += second + ((33017 + j % 112) * t.low).to_bytes(width, "little")
        elif t.mode == 14:
            word = bytes([254 if fault == "tag" and j == 4 else 3 + j % 3]) + level.to_bytes(2, "little")
        else:
            word = (level * t.low).to_bytes(5 if t.mode == 6 else t.mode, "little")
        w.words.append(word)
    return binding


@pytest.mark.parametrize(
    "tech,auto,fault",
    [
        ("cv", False, None),
        ("lsv", False, None),
        ("cv", True, None),
        ("lsv", True, None),
        ("cv", False, "trip"),
        ("lsv", True, "tag"),
        ("lsv", False, "stop"),
    ],
)
def test_scan_session(monkeypatch, tmp_path, tech, auto, fault):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    row = scan(tech, auto)
    binding = peer(row, fault)
    w = binding.wire
    api = Api(sample_binding=binding)
    try:
        plan = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        assert plan["program"]["points"] == (160 if tech == "cv" else 100)
        call(
            api,
            "instrumentPlanStart",
            dict(token=plan["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        s = api._session
        if fault == "stop":
            assert w.ready.wait(6)
            s.request_stop()
        s.thread.join(7)
        assert not s.thread.is_alive() and s.trace["closed"]
        assert s.state == ("complete" if not fault else "stopped" if fault == "stop" else "error"), (
            s.error
        )
        assert s.trace["exit_sequence"] == "sent" and w.at == len(w.events)
        items, settings, state = sessions.load(s.path)
        name, (axis, x, y, _) = items[0]
        assert state == ("incomplete" if fault in ("trip", "tag") else s.state)
        assert len(x) == (2 if fault else plan["program"]["points"]) and axis == "E"
        assert name.technique == tech.upper() and settings["conditionsFrom"] == row
        src = name.source
        assert x[0] == pytest.approx(-0.049247 if tech == "cv" else -0.051247, abs=1e-7)
        np.testing.assert_allclose(src["方案折算电位 / V vs. RHE"], x + 0.300247)
        assert not fault or len(x) == 2
        for i in range(2):
            width = len(w.words[0])
            key = f"原码字节 {i * width + 1}–{(i + 1) * width} / LE"
            assert [int(v).to_bytes(width, "little") for v in src[key]] == w.words[i : len(x) * 2 : 2]
        if fault == "trip":
            assert s.trace["series"]["window_prefix_hex"] == w.words[4].hex()
            assert s.trace["series"]["rejected"]["raw_hex"] == w.words[5].hex()
        if auto:
            np.testing.assert_array_equal(
                src["量程码"], [word[0] for word in w.words[1 : len(x) * 2 : 2]]
            )
        if not fault and tech == "cv":
            assert set(src["扫描段号"]) == {1, 2, 3}
    finally:
        api._shutdown()


def test_no_unreviewed_vertex():
    row = scan("cv")
    row["fields"]["eh"] = "1.2"
    binding = Replay(row, None)
    _, program, _ = sample_route.resolve(row)
    with pytest.raises(ValueError, match="电位"):
        sample_route.checked(binding, row, program)
    assert not binding.wire.at


@pytest.mark.parametrize("where", ["before", "after", "broken_exit"])
def test_classify_extra_words_without_accepting_a_scan(monkeypatch, tmp_path, where):
    from copy import deepcopy

    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    row = scan("lsv")
    native = sample_route.resolve(row)[0]
    peer_device = peer(row, None)
    w = peer_device.wire
    extra = b"".join(w.words[-3:])
    assert len(extra) == 12
    original = w.read

    def read(size):
        before = w.index
        raw = original(size)
        if before < w.index == len(w.words) and where != "after":
            w.data.extend(extra)
        return raw

    w.read = read
    if where == "after":
        index = w.events.index((bytes([27]), b""))
        w.events[index] = (bytes([27]), extra)
    if where == "broken_exit":
        w.events[-1] = (b"unexpected", b"")
    api = Api(sample_binding=peer_device)
    try:
        offer = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        call(
            api,
            "instrumentPlanStart",
            dict(token=offer["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        run = api._session
        run.thread.join(7)
        assert not run.thread.is_alive()
        assert run.state == "error" and run.count == 100
        assert run.trace["closed"] and run.trace["stop"]["excess_bytes"] == 12
        assert run.trace["exit_sequence"] == ("sent" if where == "before" else "pending")
        items, _, state = sessions.load(run.path)
        assert state == "incomplete" and len(items[0][1][1]) == 100
        trace = items[0][0].metadata["样品采集核查"]
        assert trace["stop"]["tail_hex"].startswith(extra.hex())
        assert sample_route.scan_tail_predates_stop(trace, native) == (where == "before")
        if where == "before":
            for key, value in (("after_esc", [12, 12]), ("before_esc", None), ("quiet_ms", 100)):
                changed = deepcopy(trace)
                changed["stop"][key] = value
                assert not sample_route.scan_tail_predates_stop(changed, native)
            assert "退出未确认" not in run.error
            assert run.trace["series"]["last_read_to_stop_ms"] >= 0
        assert not run.defer_preview("error")
        assert run.defer_preview("running")
    finally:
        api._shutdown()


def test_fixed_scan_keeps_extended_precision_until_zero_correction():
    # 22.02 received word; host 21.02 at 0x7168F3. The offset difference
    # propagates by one binary32 step into both current and charge.
    row = scan("lsv")
    row.update(basis="raw", ref={})
    row["fields"].update(ei="-0.02", ef="0.02", v="10", si="1", sens="0.0001")
    p, _, audit = sample_route.resolve(row)
    coeff = dict(zero=0.007670312654227018, gain=0.9934057593345642)
    raw = bytes.fromhex("9056a461")
    point = sample_route.channel(p, audit, coeff).sample(raw, 19, 0.0)
    assert point.value == -9.195795769301185e-07
    assert point.charge == -9.195796479843921e-08
    old = sample_route.channel(p, audit, coeff, arithmetic=None)
    assert old.sample(raw, 19, 0.0).value == -9.195795200866996e-07
    with pytest.raises(ValueError, match="版本"):
        sample_route.channel(p, audit, coeff, arithmetic="unknown")


@pytest.mark.parametrize(
    "tech,rate,mode,reads,end,fault",
    [
        ("cv", ".5", 6, 20, ".23", None),
        ("cv", ".375", 6, 20, ".23", "trip"),
        ("cv", "7.5", 5, 2, ".23", None),
        ("cv", "512.5", 2, 2, ".23", None),
        ("lsv", "50", 6, 5, "", None),
        ("lsv", "135.75", 6, 5, "", "trip"),
        ("lsv", ".125", 6, 640, "", None),
        ("lsv", "2.125", 14, 2, "", None),
        ("lsv", "3000", 2, 2, "", "stop"),
    ],
)
def test_scan_window_across_native_clocks(monkeypatch, tmp_path, tech, rate, mode, reads, end, fault):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    row = scan(tech, mode == 14)
    row["fields"]["v"] = rate
    if reads == 5:
        row["fields"].update(si=".5", ef=".2")
    if reads == 640:
        row["fields"].update(si="64", ef="-.006")
    if end:
        row["fields"]["endE"] = end
    binding = peer(row, None if fault == "trip" else fault)
    w = binding.wire
    native = sample_route.resolve(row)[0]
    native_filter_settle = native.setup[14][1] / 1000
    if fault == "trip":
        t = native.timing
        w.words[reads + 3] = (39500 * t.low).to_bytes(5, "little")
    api = Api(sample_binding=binding)
    try:
        review = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        p = review["program"]
        assert (p["mode"], p["points"], p["conversions"]) == (
            mode,
            130 if end else 4 if reads == 640 else 100,
            reads,
        )
        call(
            api,
            "instrumentPlanStart",
            dict(token=review["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        run = api._session
        if fault == "stop":
            assert w.ready.wait(5)
            run.request_stop()
        run.thread.join(7 + native_filter_settle)
        assert not run.thread.is_alive() and run.trace["closed"]
        assert run.trace["exit_sequence"] == "sent" and w.at == len(w.events)
        assert run.state == ("error" if fault == "trip" else "stopped" if fault else "complete"), (
            run.error
        )
        items, settings, state = sessions.load(run.path, single_input=True)
        if fault == "trip":
            with pytest.raises(ValueError, match="不足两个点"):
                sessions.load(run.path)
        assert settings["conditionsFrom"] == row and state == (
            "incomplete" if fault == "trip" else run.state
        )
        name, (axis, x, y, _) = items[0]
        assert axis == "E" and len(x) == len(y) == (1 if fault == "trip" else 2 if fault else p["points"])
        if fault == "trip":
            series = run.trace["series"]
            assert series["window_prefix_hex"] == b"".join(w.words[reads : reads + 3]).hex()
            assert series["rejected"]["raw_hex"] == w.words[reads + 3].hex()
        elif not fault:
            assert run.trace["series"]["conversions"] == len(x) * reads
            assert name.source["方案折算电位 / V vs. RHE"][-1] == pytest.approx(
                0.229 if end else {640: 0.026, 5: 0.2005}.get(reads, 0.051), abs=1e-7
            )
        width = len(w.words[0])
        for i in range(reads):
            key = f"原码字节 {i * width + 1}–{(i + 1) * width} / LE"
            assert [int(v).to_bytes(width, "little") for v in name.source[key]] == w.words[
                i : len(x) * reads : reads
            ]
    finally:
        api._shutdown()


@pytest.mark.parametrize(
    "fields, reason",
    [
        (dict(si=".05"), "0.1 mV"),
        (dict(si=".25"), "0.1 mV"),
        (dict(si=".5", v="200"), "逐级采样窗"),
        (dict(si=".5", v="900"), "逐级采样窗"),
        (dict(si=".5", auto="on", v="5"), "固定灵敏度"),
        (dict(si=".5", ei="-3", ef="3.6"), "0.2 mV"),
        (dict(si=".1", ef=".20255"), "0.1 mV"),
        (dict(si=".4", ef=".2022"), "匹配"),
    ],
)
def test_fine_lsv_cannot_silently_change_dac_interval(fields, reason):
    row = scan("lsv")
    row["fields"].update(fields)
    with pytest.raises(ValueError, match=reason):
        sample_route.resolve(row)
    assert fields.items() <= row["fields"].items()
