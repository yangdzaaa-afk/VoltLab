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


def peer(row, fault):
    native, program, audit = sample_route.resolve(row)
    binding = Replay(row, "stop" if fault == "stop" else None)
    w = binding.wire
    target = program["previewSetpointV"]
    assert target == -0.0503 and abs(float(audit["operationalPlan"]["fields"]["ei"]) + 0.050247) < 1e-9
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
        level = 39500 if fault == "trip" and j == 5 else 32768 + (j % 37)
        if t.mode == 14:
            word = bytes([254 if fault == "tag" and j == 4 else 3 + j % 3]) + level.to_bytes(2, "little")
        else:
            word = (level * t.low).to_bytes(t.mode, "little")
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
