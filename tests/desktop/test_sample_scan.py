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
