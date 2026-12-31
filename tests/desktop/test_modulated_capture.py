"""Exercise HMV and PSA through the editor, real Link, framing, VLT and reopen, no hardware."""

from contextlib import contextmanager
from copy import deepcopy
from itertools import count

import pytest

from tests.desktop import test_we1_plan as peer
from tests.fixtures.we1 import COEFF, word
from tools.verify.acquisition.we1_editor import design
from voltlab.acquisition import chi660, dummy, ocpt_run
from voltlab.acquisition import we1_check as w
from voltlab.acquisition.we1_record import verify
from voltlab.desktop.controllers import capture, planned_capture
from voltlab.workflow import sessions, we1_data

api = peer.api
call = peer.call
SCOPE = "we1-dummy-only"


def scenario(case, reverse=False):
    hmv = case == "hmv"
    row = design("pulse-hmv" if hmv else "strip")
    if hmv:
        row["fields"].update(ef="-0.015" if reverse else "0.015", si="3", modfreq="2.5", cycles="2")
    else:
        row["fields"].update(
            ei="-0.016" if reverse else "0.016",
            ef="0.014" if reverse else "-0.014",
            current="0.020",
            deposit="2",
            dt="0.010",
            duration="4",
        )
    return row


def install_peer(mp, row, fault=""):
    offer, _ = planned_capture.resolve(row)
    plan = w.program(**w.configuration(offer["we1"]))
    hmv = plan.method == "HMV"
    spec = plan.channel(COEFF)
    wire = peer.Wire(dummy.sweep_check("CV", 10, 20, True), "")
    wire.write_timeout = 1.0
    del wire.steps[10:]
    hdr = bytes.fromhex("55 aa")
    sequence = list(plan.setup if hmv else plan.setup(COEFF, 1))
    sequence.insert(18 if hmv else 16, (ocpt_run._packet(2), 17))
    for packet, _ in sequence:
        if packet[0] == 7:
            for i in range(1, 128):
                wire.steps.append((hdr + packet, ((32768 + i % 7) * 9999).to_bytes(4, "little")))
        else:
            wire.steps.append(
                (hdr + packet, (32768 * 50000).to_bytes(4, "little") if packet == w.CHECK else b"")
            )
    original = wire.write
    wire.tables = []

    def write(data):
        if data == w.hmv_resistor.IDLE:
            assert hmv and not wire.tables
            wire.tables.append(data)
            wire.rx += bytes([128])
            return len(data)
        return original(data)

    wire.write = write
    wire.launch = plan.request if hmv else plan.request(COEFF)
    if hmv:
        payload = b"".join(word(spec, i * 1e-6)[:5] + word(spec, -i * 1e-6)[5:] for i in range(1, 6))
    else:
        payload = b"".join(word(spec, i * 0.001) for i in range(13))
        if fault != "missing":
            payload += bytes([99])
    if fault == "extra":
        payload += bytes([1])
    if fault == "stop":
        wire.fault = "stop"
        payload = payload[: 3 * spec.size]
    wire.steps.append((hdr + wire.launch, payload))
    wire.steps.extend((hdr + packet, b"") for packet, _ in plan.finish)

    @contextmanager
    def isolated(port, *, confirmed, trace):
        assert confirmed and port == "COM3"
        trace.update(firmware=dict(version="22.02", revision="2022-10-11"))
        try:
            yield chi660.Link(wire, trace)
        finally:
            trace.update(closed=True)

    mp.setattr(w, "isolated", isolated)
    mp.setattr(chi660, "sleep", lambda _: None)
    mp.setattr(ocpt_run, "sleep", lambda _: None)
    mp.setattr(w, "sleep", lambda _: None)
    mp.setattr(ocpt_run, "perf_counter", lambda c=count(): next(c) / 1000)
    mp.setattr(w, "perf_counter", lambda c=count(): next(c) / 64)
    mp.setattr(capture.device_gate, "blocked", lambda p: False)
    return wire


def run(api, mp, row, fault=""):
    offer = call(api, "instrumentPlanReview", dict(row=row, scope=SCOPE))
    wire = install_peer(mp, row, fault)
    call(
        api,
        "instrumentPlanStart",
        dict(
            token=offer["token"],
            port="COM3",
            scope=SCOPE,
            paper={},
            confirmed=True,
            acceptRdeDisconnected=row["tech"] == "hmv",
            acceptVariableEndpoint=row["tech"] == "psa",
        ),
    )
    session = api._session
    if fault == "stop":
        assert wire.gate.wait(3)
        session.stop.set()
    session.thread.join(6)
    assert not session.thread.is_alive() and not wire.steps, session.error
    assert session.trace["closed"] and session.trace["exit_sequence"] == "sent"
    return session, wire


@pytest.mark.parametrize("case", ["hmv", "psa"])
@pytest.mark.parametrize("reverse", [False, True])
def test_capture(api, monkeypatch, case, reverse):
    row = scenario(case, reverse)
    session, wire = run(api, monkeypatch, row)
    assert not session.error, session.error
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    we1_data.check_complete(items)
    assert settings["plannedDeviceCheck"]["row"] == row
    assert items[0][0].metadata["实验方案"]["fields"] == row["fields"]
    trace = deepcopy(items[0][0].metadata["WE1 原始记录"])
    record = verify(trace)
    if case == "hmv":
        assert wire.tables == [bytes.fromhex("0080") * 200]
        assert len(record.samples) == 5 and record.spec.interval == pytest.approx(0.8)
        assert items[0][1][1][-1] == pytest.approx(-0.015 if reverse else 0.015)
        trace["configuration"]["profile"]["cycles"] = 1
    else:
        assert not wire.tables and len(record.samples) == 13 and len(record.monitor) == 127
        assert trace["series"]["terminal_hex"] == "63"
        assert settings["plannedDeviceCheck"]["strippingIntervalSeconds"] == 0.01
        assert settings["plannedDeviceCheck"]["depositionSeconds"] == 2
        assert items[0][1][1][-1] == pytest.approx(0.13)
        assert "采样间隔 / s" not in items[1][0].metadata
        next(step for step in trace["steps"] if step["slot"] == 7)["reply_hex"] = "00000000"
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize(("case", "fault"), [("hmv", "extra"), ("psa", "missing"), ("psa", "extra")])
def test_bad_end(api, monkeypatch, case, fault):
    session, _ = run(api, monkeypatch, scenario(case), fault)
    assert session.error and sessions.load(session.path)[2] != "complete"


@pytest.mark.parametrize(
    ("case", "edit"),
    [
        ("hmv", dict(rpm="400")),
        ("hmv", dict(cycles="5")),
        ("hmv", dict(si="2")),
        ("psa", dict(dt=".0100005")),
        ("psa", dict(deposit="2.01")),
        ("psa", dict(current=".021")),
    ],
)
def test_reject(api, case, edit):
    row = scenario(case)
    row["fields"].update(edit)
    assert not api.call("instrumentPlanReview", dict(row=row, scope=SCOPE))["ok"]
    assert api._session is None


@pytest.mark.parametrize("case", ["hmv", "psa"])
def test_stop_between_packets(api, monkeypatch, case):
    from voltlab.acquisition.we1_record import verify_stopped

    session, wire = run(api, monkeypatch, scenario(case), "stop")
    assert not session.error and wire.stops == 2, session.error
    items, _, state = sessions.load(session.path)
    assert state == "stopped" and len(items[0][1][1]) == 3
    we1_data.check_complete(items, stopped=True)
    if case == "psa":
        assert all(n.metadata["计划点数"] is None for n, _ in items)
        assert [n.metadata["保护点数"] for n, _ in items] == [299, 2000]
    trace = deepcopy(items[0][0].metadata["WE1 原始记录"])
    trace["series"]["partial_hex"] = "00"
    with pytest.raises(ValueError):
        verify_stopped(trace)


@pytest.mark.parametrize("case", ["hmv", "psa"])
def test_rhe_and_required_acknowledgement(api, monkeypatch, case):
    from decimal import Decimal

    row = scenario(case)
    row.update(basis="rhe", ref=dict(kind="total", offset=".300"))
    for k in ("ei", "ef"):
        row["fields"][k] = str(Decimal(row["fields"][k]) + Decimal(".300"))
    offer = call(api, "instrumentPlanReview", dict(row=row, scope=SCOPE))
    assert not api.call(
        "instrumentPlanStart",
        dict(token=offer["token"], port="COM3", scope=SCOPE, paper={}, confirmed=True),
    )["ok"]
    assert api._session is None
    session, _ = run(api, monkeypatch, row)
    assert not session.error, session.error
    items, _, state = sessions.load(session.path)
    assert state == "complete"
    we1_data.check_complete(items)
    meta = items[0][0].metadata
    assert meta["输入方案标度审核（非样品校正）"]["inputPlan"] == row
    assert float(meta["实验方案"]["fields"]["ef"]) == float(scenario(case)["fields"]["ef"])
