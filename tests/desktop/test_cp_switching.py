"""Potential-priority CP, through the single-run desktop path without USB."""

from copy import deepcopy

import pytest

from tests.desktop import test_we1_plan as lab
from tests.desktop.test_planned_capture_we1_bridge import review, start
from tests.fixtures.we1 import COEFF, word
from tools.verify.acquisition.we1_editor import design
from voltlab.acquisition import we1_record
from voltlab.workflow import sessions
from voltlab.workflow.prefix import visible_name

api = lab.api


def switch_row(first="c", holds=True):
    row = design("hold")
    row["fields"].update(
        switch="potential", el="-.025", eh=".021", initial=first, segments="3", anodic=".038"
    )
    if not holds:
        row["fields"].update(lowT="0", highT="0")
    return row


def simulate(monkeypatch, row, fault=""):
    first = row["fields"]["initial"]
    wire, _, p = lab.substitute(
        monkeypatch, row, "cp-split" if fault == "split" else "stop" if fault == "stop" else ""
    )
    spec = p.channel(COEFF)
    blocks = []
    for j, n in enumerate((11, 14, 7)):
        tag = int(first == "a") ^ (j % 2)
        end = (-0.026, 0.022)[tag]
        for i in range(1, n + 1):
            value = end * i / n
            blocks.append(bytes([tag]) + word(spec, value)[1:])
        blocks.extend([bytes([3 - tag]) + word(spec, 0)[1:]] * p.counts[tag + 2])
    if fault in ("hold-first", "wrong-sign", "missing-voltage", "unplanned-hold", "no-limit"):
        # No voltage point at the limit. Preserve measured samples only.
        tag = int(first == "a")
        entry = bytes([3 - tag]) + word(spec, (-0.1 if tag else 0.1))[1:]
        if fault == "wrong-sign":
            entry = bytes([3 - tag]) + word(spec, (0.1 if tag else -0.1))[1:]
        if fault == "missing-voltage":
            blocks[:12] = [entry]
        elif fault == "unplanned-hold":
            blocks[10:11] = [entry]
        elif fault == "no-limit":
            blocks.pop(10)
        else:
            blocks[10:12] = [entry]
    terminal = b"\x63"
    if fault == "split":
        terminal = blocks[15][:1]
        wire.late = blocks[15][1:]
        blocks = blocks[:15]
    elif fault == "stop":
        terminal = b""
        blocks = blocks[:15]
    elif fault == "early":
        blocks.pop()
    elif fault == "wrong":
        blocks[11] = b"\x02" + blocks[11][1:]
    elif fault == "timeout":
        blocks = [word(spec)] * 40
    elif fault == "guard":
        blocks[2] = word(spec, -0.051)
    elif fault == "tail":
        terminal += b"\x64"
    payload = b"".join(blocks) + terminal
    index = next(i for i, (tx, _) in enumerate(wire.steps) if tx[2:] == wire.launch)
    wire.steps[index] = (wire.steps[index][0], payload)
    return wire, p


def prepare(api, monkeypatch, *, first="c", holds=True, fault=""):
    row = switch_row(first, holds)
    wire, p = simulate(monkeypatch, row, fault)
    offer = review(api, row)
    assert offer["nativeCP"]["switch"] == "potential"
    assert offer["nativeCP"]["hardwareVerified"] is False
    assert offer["nativeCP"]["guardUV"] == 50000
    assert offer["program"]["points"] == p.timing.count
    assert not p.timed
    reply = start(api, offer)
    return wire, reply


@pytest.mark.parametrize("first", ["a", "c"])
@pytest.mark.parametrize("holds", [True, False])
def test_switching_and_reopen(api, monkeypatch, tmp_path, first, holds):
    wire, reply = prepare(api, monkeypatch, first=first, holds=holds)
    api._session.thread.join(5)
    status = lab.call(api, "poll")
    assert status["state"] == "complete", (status.get("error"), api._session.error)
    assert not wire.steps
    items, settings, state = sessions.load(tmp_path / reply["record"])
    assert state == "complete" and len(items) == 1 + int(holds)
    assert settings["plannedDeviceCheck"]["row"]["fields"]["switch"] == "potential"
    e = items[0][0]
    mark = visible_name(e, 11, bookmark=True)
    assert mark.metadata["计划点数"] is None and "已到限段实收点数" not in mark.metadata
    assert e.metadata["已到限段实收点数"] == [11, 14, 7]
    assert e.source["恒流段号"].tolist() == [1] * 11 + [2] * 14 + [3] * 7
    trace = e.metadata["WE1 原始记录"]
    series = trace["series"]
    assert series["expected_points"] is None and series["terminal_hex"] == "63"
    assert series["cp_segment_points"] == [11, 14, 7]
    assert series["endpoint_limit"] > series["received"]
    assert bytes.fromhex(series["request_hex"])[44:46] == b"\0\0"
    if holds:
        assert items[1][0].source["状态字节"].tolist() == (
            [3] * 10 + [2] * 15 + [3] * 10 if first == "c" else [2] * 15 + [3] * 10 + [2] * 15
        )
    verified = we1_record.verify(trace)
    assert len(verified.samples) == sum(len(d[1]) for _, d in items)
    assert verified.summary()["expected_points"] is None
    bad = deepcopy(trace)
    bad["series"]["cp_segment_points"] = [12, 13, 7]
    with pytest.raises(ValueError, match="实际换向"):
        we1_record.verify(bad)
    assert lab.call(api, "restore", reply["record"])[2] == "complete"


@pytest.mark.parametrize("first", ["a", "c"])
def test_device_enters_hold_before_a_stored_limit_sample(api, monkeypatch, tmp_path, first):
    wire, reply = prepare(api, monkeypatch, first=first, fault="hold-first")
    api._session.thread.join(6)
    assert lab.call(api, "poll")["state"] == "complete"
    items, _, state = sessions.load(tmp_path / reply["record"])
    assert state == "complete" and not wire.steps
    v, (_, x, y, _) = items[0]
    assert len(x) == 31
    assert all(-0.025 < value < 0.021 for value in y[:10])
    assert v.metadata["已换向段实收点数"] == [10, 14, 7]
    assert v.metadata["未采到限值的保持切换段"] == [1]
    assert "已到限段实收点数" not in v.metadata
    for name, _ in items:
        prefix = visible_name(name, 2, bookmark=True)
        assert "未采到限值的保持切换段" not in prefix.metadata
        assert "已换向段实收点数" not in prefix.metadata
    trace = v.metadata["WE1 原始记录"]
    assert trace["series"]["cp_hold_transitions"] == [1]
    assert we1_record.verify(trace).samples[10].tag == (3 if first == "c" else 2)
    bad = deepcopy(trace)
    del bad["series"]["cp_hold_transitions"]
    with pytest.raises(ValueError, match="换段依据"):
        we1_record.verify(bad)
    assert lab.call(api, "restore", reply["record"])[2] == "complete"


@pytest.mark.parametrize("fault", ["stop", "split"])
def test_switching_stop_in_hold(api, monkeypatch, tmp_path, fault):
    wire, reply = prepare(api, monkeypatch, fault=fault)
    assert wire.gate.wait(5)
    result = lab.call(api, "end", dict(record=reply["record"]))
    assert result["state"] == "stopped", result.get("error")
    data, _, state = sessions.load(tmp_path / reply["record"])
    assert state == "stopped" and [len(d[1]) for _, d in data] == [11, 4]
    trace = data[0][0].metadata["WE1 原始记录"]
    assert len(we1_record.verify_stopped(trace).samples) == 15
    assert data[0][0].metadata["计划点数"] is None
    if fault == "split":
        assert trace["series"]["pending_tag_hex"] == "03" and trace["stop"]["excess_bytes"] == 4
        bad = deepcopy(trace)
        bad["series"]["pending_tag_hex"] = "02"
        with pytest.raises(ValueError):
            we1_record.verify_stopped(bad)


@pytest.mark.parametrize(
    "fault",
    [
        "early",
        "wrong",
        "timeout",
        "guard",
        "tail",
        "wrong-sign",
        "missing-voltage",
        "unplanned-hold",
        "no-limit",
    ],
)
def test_invalid_switch_never_completes(api, monkeypatch, tmp_path, fault):
    wire, reply = prepare(
        api, monkeypatch, fault=fault, holds=fault not in ("unplanned-hold", "no-limit")
    )
    api._session.thread.join(6)
    assert not api._session.thread.is_alive()
    assert api._session.error
    assert sessions.load(tmp_path / reply["record"])[2] != "complete"


@pytest.mark.parametrize(
    "bad",
    [
        dict(current="-.046"),
        dict(anodic=".046"),
        dict(el="-.044"),
        dict(eh=".042"),
        dict(eh="0"),
        dict(aux="on"),
        dict(lowT=".001"),
        dict(cathTime=".405"),
    ],
)
def test_unreachable_or_unsafe_switch_fails_review(api, bad):
    row = switch_row()
    row["fields"].update(bad)
    assert not api.call("instrumentPlanReview", dict(row=row, scope="external-we1-only"))["ok"]
    assert api._session is None


def test_rhe_switch_and_density(api, monkeypatch, tmp_path):
    raw = switch_row()
    simulate(monkeypatch, raw)
    row = deepcopy(raw)
    row.update(basis="rhe", ref={"kind": "total", "offset": ".3"}, area=".2", currentBasis="density")
    row["fields"].update(el=".275", eh=".321", current="-.2", anodic=".19")
    offer = review(api, row)
    assert offer["nativeCP"]["lowV"] == pytest.approx(-0.025)
    reply = start(api, offer)
    api._session.thread.join(6)
    items, settings, state = sessions.load(tmp_path / reply["record"])
    assert state == "complete" and settings["plannedDeviceCheck"]["row"] == row
    assert items[0][0].source["方案设定电流密度 / (mA/cm²)"].tolist() == pytest.approx(
        [-0.2] * 11 + [0.19] * 14 + [-0.2] * 7
    )


def test_calibration_cannot_collapse_thresholds_or_zero_a_hold():
    from voltlab.acquisition.checks import we1_cp
    from voltlab.experiments import we1_plan

    config, _ = we1_plan.resolve(switch_row())
    plan = lab.w.program(**lab.w.configuration(config))
    packet = plan.request(COEFF)
    for offset, part in ((4, bytes([0, 128])), (6, bytes([0, 128])), (68, packet[72:76])):
        with pytest.raises(ValueError, match="标定"):
            we1_cp.wire_request(plan, packet[:offset] + part + packet[offset + len(part) :])
