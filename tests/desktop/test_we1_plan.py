"""From an editor row through real link/recorder code to a reopened VLT, no USB."""

import itertools
import struct
from contextlib import contextmanager
from copy import deepcopy
from threading import Event
from time import sleep

import pytest

from tests.desktop import test_we1_live
from tests.experiments.test_station import setup_row
from tests.fixtures.we1 import COEFF, word
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660, dummy, ocpt_run
from voltlab.acquisition import we1_check as w
from voltlab.acquisition.we1_record import verify, verify_stopped
from voltlab.desktop.controllers import capture
from voltlab.experiments import we1_plan
from voltlab.workflow import sessions

api = test_we1_live.api
call = test_we1_live.call
REVIEW, START = "instrumentWe1PlanReview", "instrumentWe1PlanStart"


def design(tech, reverse=False, **extra):
    row = setup_row(tech)
    row.update(basis="raw", ref={}, version=2, name="模拟负载 01")
    f = row["fields"]
    if tech != "cp":
        f.update(qt="0")
    if tech == "cv":
        f.update(ei="0", el="-.01", eh=".01", cl="2", pn="n" if reverse else "p", v="20")
    if tech == "lsv":
        f.update(ei=".01" if reverse else "-.01", ef="-.01" if reverse else ".01", v="20")
    if tech == "it":
        f.update(ei="-.005" if reverse else ".005", dt=".02", duration="2")
    if tech == "cp":
        f.update(
            current="-.01",
            anodic=".01",
            el="-.05",
            eh=".05",
            dt=".02",
            segments="2",
            initial="a" if reverse else "c",
            cathTime=".5",
            anTime=".5",
        )
    f.update(extra)
    return row


def reviewed(api, row):
    result = call(api, REVIEW, {"row": row})
    assert result["load"] == "WE1" and not result["sampleAllowed"] and result["inputPlan"] == row
    return dict(token=result["token"], row=row, target="local", port="COM3", we1Connected=True)


class Wire(Replies):
    def __init__(self, plan, fault):
        echo = b"\x55\xaa"
        cal = struct.pack(
            "<18I",
            *[
                round(32768 * 50000 * (1 + x / s))
                for x, s in zip(
                    [0.0] * 4 + [9.0, -2.4, -9.0, 2.4] + [0.0] * 10, (10, 2.5) * 9, strict=True
                )
            ],
        )
        steps = [
            (echo + query, response)
            for query, response in (
                (chi660.RATIO_QUERY, (1 << 31).to_bytes(4, "little")),
                (chi660.ADC_PREFIX_QUERY, cal[:4]),
                (chi660.ADC_RECORD_QUERY, cal),
                (chi660.PROFILE_QUERY, b"\0"),
            )
        ]
        steps.extend(
            (echo + ocpt_run._packet(slot, *args), b"")
            for slot, *args in [(1,), (93, 0), (94, 0), (95, 0), (92, 1), (91, 1)]
        )
        coeff = dict(COEFF, span=getattr(plan, "span", 10.0))
        spec = plan.channel(coeff)
        self.fault = fault
        self.stops = 0
        self.gate = Event()
        self.started = False
        self.partial = False
        setup = list(plan.setup)
        if plan.method in w.ADC_METHODS:
            setup.insert(17, (b"\x02\x00\x00\x00", 17))
        for packet, delay in setup:
            preflight = int((32768 - (210 if fault == "startup" else 0)) * 50000).to_bytes(4, "little")
            steps.append((echo + packet, preflight if packet == w.CHECK else b""))
            if fault == "startup" and packet == w.CHECK:
                break
        else:
            if plan.method == "CP":
                from voltlab.acquisition.checks import dac

                packet = plan.request(dict(coeff, hold_gain=dac.scale(1.0)))
                self.launch = (
                    packet[:30]
                    + plan.counts[3].to_bytes(2, "little")
                    + plan.counts[2].to_bytes(2, "little")
                    + plan.segments.to_bytes(2, "little")
                    + packet[36:]
                )
                data = (
                    b"".join(
                        bytes([tag]) + word(spec, {2: -0.05, 3: 0.05}.get(tag, 0))[1:]
                        for tag in w.cp_tags(plan)
                    )
                    + b"\x63"
                )
                if fault == "stop":
                    data = data[: (55 if plan.current_count else 4) * spec.size]
                if fault == "cp-split":
                    data = data[: 6 * spec.size + 1]
                    self.late = bytes.fromhex("f25a0015")
            else:
                self.launch = plan.request(coeff) if plan.method == "CPCR" else plan.request
                data = b"".join(word(spec, ((i % 9) - 4) * 1e-6) for i in range(spec.length))
                if fault in ("stop", "short", "guard"):
                    data = data[: 4 * spec.size]
                    if fault == "short":
                        data += b"\x71"
                    elif fault == "guard":
                        data += word(spec, 150e-6)
                if fault == "extra":
                    data += b"\x71"
            steps.append((echo + self.launch, data))
        steps.extend((echo + pkt, b"") for pkt, delay in plan.finish)
        super().__init__(steps)

    def write(self, value):
        if value == b"\x1b":
            self.stops += 1
            self.started = False
            if self.stops == 2 or (self.stops == 4 and getattr(self, "two_stage", False)):
                self.rx += getattr(self, "late", b"")
                self.rx += ocpt_run.MARKER
            return 1
        if self.fault == "exit" and self.stops == 2 and value == b"\x55":
            return 0
        if value == getattr(self, "launch", None):
            self.started = True
        return super().write(value)

    def read(self, n):
        if self.started and not self.rx and self.fault in ("stop", "cp-split"):
            self.gate.set()
            sleep(0.005)
        return super().read(1 if self.started else n)


def substitute(monkeypatch, row, fault=""):
    config, review = we1_plan.resolve(row)
    plan = w.program(**w.configuration(config))
    wire = Wire(plan, fault)
    waits = []
    clock = itertools.count()
    monkeypatch.setattr(chi660, "sleep", lambda t: None)
    monkeypatch.setattr(ocpt_run, "sleep", lambda t: None)
    monkeypatch.setattr(ocpt_run, "perf_counter", lambda: next(clock) * 0.001)
    monkeypatch.setattr(w, "sleep", waits.append)
    if fault == "short":
        monkeypatch.setattr(w, "perf_counter", lambda: next(clock) * 0.001)
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)

    @contextmanager
    def connection(port, *, confirmed, trace):
        assert port == "COM3" and confirmed
        trace.update(firmware=dict(version="22.02", revision="2022-10-11"))
        try:
            yield chi660.Link(wire, trace)
        finally:
            trace.update(closed=True)

    monkeypatch.setattr(w, "isolated", connection)
    return wire, waits, plan


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("tech", ["cv", "lsv", "it", "cp"])
def test_planned_capture(api, monkeypatch, tmp_path, tech, reverse):
    row = design(tech, reverse)
    wire, waits, plan = substitute(monkeypatch, row)
    request = reviewed(api, row)
    start = call(api, START, request)
    row["name"] = "已修改"
    api._session.thread.join(4)
    result = call(api, "poll")
    assert result["state"] == "complete" and result["frame"], result.get("error")
    assert not wire.steps
    items, settings, state = sessions.load(tmp_path / start["record"])
    name, (kind, x, y, _) = items[0]
    trace = name.metadata["WE1 原始记录"]
    assert name.metadata["实验方案"] == design(tech, reverse)
    assert trace["closed"] and trace["exit_sequence"] == "sent"
    assert state == "complete" and settings["basis"] == "original"
    checked = verify(trace)
    assert y.tolist() == [s.value for s in checked.samples]
    if tech != "cp":
        assert waits == [0.001, 0.001] and wire.stops == 2
        assert x.tolist() == list(dummy.coordinates(plan, checked.spec))
        assert checked.summary()["unit"] == "A" and kind == ("t" if tech == "it" else "E")
        if tech == "cv":
            assert x[0] == 0 and x[10] == pytest.approx(-0.01 if reverse else 0.01)
            assert x[-1] == pytest.approx(0.009 if reverse else -0.009)
            assert name.source["扫描段号"].tolist() == [1] * 10 + [2] * 20
        corrupt = deepcopy(trace)
        corrupt["driver_revision"] = 7
        with pytest.raises(ValueError):
            verify(corrupt)
    else:
        assert name.source["设定电流 / mA"][0] == (0.01 if reverse else -0.01)
    assert not api.call(START, request)["ok"]


@pytest.mark.parametrize("tech", ["cv", "lsv", "it"])
@pytest.mark.parametrize("fault", ["stop", "short", "startup", "guard", "extra", "exit"])
def test_interrupted(api, monkeypatch, tmp_path, tech, fault):
    row = design(tech)
    wire, waits, plan = substitute(monkeypatch, row, fault)
    start = call(api, START, reviewed(api, row))
    if fault == "stop":
        assert wire.gate.wait(3)
        live = test_we1_live.wait_for_frame(api)
        assert live["points"] == 4
        mark = call(api, "pin", dict(note="阶段核查"))
        result = call(api, "end", dict(record=start["record"]))
    else:
        api._session.thread.join(4)
        result = call(api, "poll")
    assert result["state"] == ("stopped" if fault == "stop" else "error"), result.get("error")
    run = api._session
    assert run.trace["closed"] and wire.stops == (0 if fault == "startup" else 2)
    assert (run.trace["exit_sequence"] == "sent") == (fault != "exit")
    if fault == "short":
        assert run.trace["series"]["partial_hex"] == "71"
    if fault == "stop":
        path = tmp_path / start["record"]
        data, settings, status = sessions.load(path)
        prefix, _, marked = sessions.load(path, mark, cut=True)
        assert status == "stopped" and marked == "bookmark"
        assert len(data[0][1][1]) == len(prefix[0][1][1]) == 4
        assert data[0][0].metadata["计划点数"] == plan.count
        assert data[0][0].metadata["实验方案"] == row
    with pytest.raises(ValueError):
        verify(run.trace)


def test_stop_after_cp_tag_does_not_add_a_point(api, monkeypatch, tmp_path):
    row = design("cp")
    wire, _, _ = substitute(monkeypatch, row, "cp-split")
    request = call(api, START, reviewed(api, row))
    assert wire.gate.wait(4)
    result = call(api, "end", dict(record=request["record"]))
    assert result["state"] == "stopped", result.get("error")
    data, _, status = sessions.load(tmp_path / request["record"])
    name, (_, x, _, _) = data[0]
    assert status == "stopped" and len(x) == 6
    trace = name.metadata["WE1 原始记录"]
    assert trace["stop"]["excess_bytes"] == 4 and trace["series"]["pending_tag_hex"] == "00"
    assert len(verify_stopped(trace).samples) == 6
    with pytest.raises(ValueError):
        verify(trace)
    for key, field, bad in [
        ("series", "pending_tag_hex", "01"),
        ("series", "pending_tag_hex", ""),
        ("series", "partial_hex", "01"),
        ("stop", "replies", ["00", "aa"]),
        ("stop", "tail_hex", "ffffffff" + ocpt_run.MARKER.hex()),
        ("stop", "sent", 1),
        ("stop", "excess_bytes", 3),
        ("series", "terminal_hex", "63"),
    ]:
        corrupted = deepcopy(trace)
        corrupted[key][field] = bad
        with pytest.raises((ValueError, OSError)):
            verify_stopped(corrupted)


def test_refuse_before_discovery(api, monkeypatch):
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("enumerated a port"))
    row = design("cv")
    for invalid in [
        dict(row, basis="rhe"),
        dict(row, waitBefore="先停"),
        dict(row, macro={}),
        design("cv", endE="0"),
        design("cv", cl="3"),
        design("cv", auto="on"),
        design("lsv", v="20.00000000000000001"),
        design("lsv", aux="on"),
        design("it", ei="0.005000000000000001"),
        design("it", charge="-0.1"),
        design("cp", current=".01"),
        design("cp", switch="potential"),
    ]:
        assert not api.call(REVIEW, dict(row=invalid))["ok"], invalid
    for change in [
        dict(row=design("cv", True)),
        dict(row=dict(row, name="different")),
        dict(target="remote"),
        dict(we1Connected=1),
        dict(method="CP"),
    ]:
        p = reviewed(api, row)
        assert not api.call(START, dict(p, **change))["ok"]
        assert not api.call(START, p)["ok"]
    assert not api.call("instrumentWe1Start", dict(test_we1_live.PAYLOAD, method="CV"))["ok"]
    assert api._session is None


@pytest.mark.parametrize("method", ["CV", "LSV", "i-t", "CP"])
def test_acceptance_runner(monkeypatch, tmp_path, method):
    from tools.verify.acquisition import we1_plan as runner

    row = runner.design(method, False)
    wire, _, _ = substitute(monkeypatch, row)
    read = wire.read

    def paced(n):
        if wire.started:
            sleep(0.002)
        return read(n)

    monkeypatch.setattr(wire, "read", paced)
    monkeypatch.setattr(runner.link660, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(runner.link660, "require_idle", lambda: None)
    args = ["--port", "COM3", "--method", method, "--output", str(tmp_path / "once"), "--we1-connected"]
    assert runner.main(args) == 0
    with pytest.raises(SystemExit):
        runner.main(args)
