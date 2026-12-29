"""User-designed timed programs over the regular VLRX receiver and analysis stack."""

from copy import deepcopy
from io import BytesIO

import numpy as np
import pytest

from voltlab.acquisition import framing
from voltlab.acquisition.potential_stream import trial
from voltlab.acquisition.rx_capture import Capture, read
from voltlab.data import TraceName
from voltlab.data.potential_program import parse
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.experiments.station import program, rebase, resolve_stages
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.stages import statistics

REF = {"kind": "total", "offset": 0.25}


def row(method, **updates):
    values = {key: FIELDS[key][1] for key in METHODS[method][1]}
    return dict(tech=method, basis="rhe", ref=REF, fields=dict(values, **updates))


def receive(entry):
    data, title = trial(*resolve_stages(entry))
    return read(BytesIO(data), title, TraceName)


@pytest.mark.parametrize(
    ("method", "stages", "points"), [("ca", 2, 2000), ("cc", 2, 2000), ("step", 2, 150), ("ssf", 4, 1060)]
)
def test_trial_uses_editor_timing_and_physical_voltages(method, stages, points):
    entry = row(method)
    assert program(entry, summary=True)["samples"] == points
    items = receive(entry)
    name, (kind, x, y, _) = items[0]
    assert kind == ("C" if method == "cc" else "t")
    assert name.metadata["来源"] == "合成自检" and "内置电阻" not in name.metadata
    assert len(x) == len(y) == points and all(len(c) == points for c in name.source.values())
    assert name.metadata["初始电位 / V"] == pytest.approx(-0.05)
    assert np.all(np.diff(x) > 0)
    assert x[-1] == pytest.approx(program(entry)["duration"] - float(entry["fields"]["qt"]))
    converted = dict(entry, basis="raw", fields=rebase(entry, "raw"))
    n2, (_, x2, y2, _) = receive(converted)[0]
    np.testing.assert_allclose(x, x2)
    np.testing.assert_array_equal(y, y2)
    assert n2.metadata["模拟电阻 / Ω"] == name.metadata["模拟电阻 / Ω"]
    summary = statistics(items, dict(ref=REF))
    assert summary["complete"] == summary["groups"] == stages
    assert not summary["estimated"]
    assert not any(r["invalid"] for r in summary["rows"])


def test_intervals_and_raw_electrode_shift_do_not_change_charge():
    entry = row("ca", ei=0.25, eh=0.75, el=-0.25, fast=0.05, pulse=0.3, count=3, qt=7, sens=1e-4)
    items = receive(entry)
    name, (_, x, i, _) = items[0]
    r = name.metadata["模拟电阻 / Ω"]
    expected = 0.5 * (1 + np.exp(-np.arange(1, 7) / 2)) / r
    np.testing.assert_allclose(i[:6], expected, atol=2.5 * 1e-4 / 65536)
    np.testing.assert_allclose(x, np.arange(1, 19) * 0.05)
    rhe = statistics(items, dict(ref=REF, stageTail="50"))
    raw = statistics(items, dict(stageTail="50"))
    np.testing.assert_allclose([s["level"] for s in rhe["rows"]], [0.75, -0.25, 0.75])
    np.testing.assert_allclose([s["level"] for s in raw["rows"]], [0.5, -0.5, 0.5])
    q = np.sum(i.reshape(3, 6), axis=1) * 0.05e6
    for report in (rhe, raw):
        np.testing.assert_allclose([s["charge"] for s in report["rows"]], q, rtol=2e-6)
        assert all(s["tailCount"] == 3 for s in report["rows"])


def test_cc_matches_ca_for_identical_current_integrating_trial():
    common = dict(ei=0.1, fast=0.01, pulse=0.2, count=4)
    ca = receive(row("ca", el=0.1, eh=0.65, **common))
    cc = receive(row("cc", ef=0.65, **common))
    i = ca[0][1][2]
    charge = cc[0][1][2]
    np.testing.assert_allclose(cc[0][0].source["电流 / A"], i, rtol=1e-7)
    np.testing.assert_allclose(charge, np.cumsum(i) * 0.01, atol=3e-12)
    assert not statistics(cc, {})["estimated"]


def test_zero_slots_partial_intervals_and_identical_levels():
    entry = row("step", steps="0.2:0,0.4:0.235,0.4:0.25,-0.3:0.11", dt=0.05, cycles=3)
    items = receive(entry)
    name, (_, x, _, _) = items[0]
    assert len(x) == 33
    assert x[4] == pytest.approx(0.285) and x[11] == pytest.approx(0.645)
    assert name.metadata["不足一个采样周期的总时长 / s"] == pytest.approx(0.135)
    groups = statistics(items, dict(ref=REF))["rows"]
    assert [r["step"] for r in groups] == [2, 3, 4] * 3
    assert [r["n"] for r in groups] == [4, 5, 2] * 3
    assert [r["cycle"] for r in groups] == [1] * 3 + [2] * 3 + [3] * 3


def test_ssf_sweep_direction_partial_step_and_coulomb_reset():
    entry = row(
        "ssf", sequence="0.20:0.317:100:0.2:0.35,0.4:0.4:0:0.3:0.3,0.4:0.3:200:0.2:0", si=10, dt=0.1
    )
    items = receive(entry)
    name, (_, x, y, _) = items[0]
    assert len(x) == 27
    fields = name.source
    np.testing.assert_allclose(fields["设定电位 / mV"][:11], np.arange(-40, 70, 10), atol=1e-10)
    assert x[11] == pytest.approx(1.27)
    assert x[14] == pytest.approx(1.62)
    q = fields["阶跃段内累积电量 / C"]
    assert np.all(q[:11] == 0) and np.all(q[17:] == 0)
    for first in (11, 14):
        np.testing.assert_allclose(q[first : first + 3], np.cumsum(y[first : first + 3]) * 0.1)
    sweep = prepare(items, dict(mode="ssfSweep", ref=REF, paper={}))
    assert sweep[0][0] == "Potential (V vs. RHE)"
    assert [a[0] for a in sweep[1]] == ["扫描 1", "扫描 5"]
    np.testing.assert_allclose(sweep[1][1][1], np.linspace(0.39, 0.30, 10))
    assert [s["step"] for s in sweep.stages["rows"]] == [1, 2, 4, 5]
    assert sweep.stages["rows"][0]["to"] == pytest.approx(0.317)
    hold = prepare(items, dict(mode="ssfHold", ref=REF, paper={}))
    assert [a[0] for a in hold[1]] == ["阶跃 2", "阶跃 4"]
    for _, t, _, _ in hold[1]:
        np.testing.assert_allclose(t, [0.1, 0.2, 0.3])


@pytest.mark.parametrize("method", ["ca", "cc", "step", "ssf"])
def test_frame_boundaries_and_truncation(method):
    data, title = trial(*resolve_stages(row(method)))
    fp = BytesIO(data)
    capture = Capture(fp, title)
    while capture.advance(fp):
        if capture.count < 2:
            continue
        items = capture.traces(TraceName)
        summary = statistics(items, dict(ref=REF))
        last = summary["rows"][-1]
        assert last["last"] == capture.count and summary["complete"] <= summary["groups"]
        if not last["complete"]:
            assert last["tail"] is last["sigma"] is None
    cut = read(BytesIO(data[:-7]), title, TraceName)
    assert cut[0][0].metadata["接收状态"] == "异常截断"
    assert len(cut[0][1][1]) < capture.count


def test_reject_disagreements_before_recording():
    plan, axis, sens = resolve_stages(row("step"))
    raw, _ = trial(plan, axis, sens)
    spec, header, _ = framing.descriptor(BytesIO(raw))
    with pytest.raises(ValueError, match="合成"):
        Capture(BytesIO(framing.header(spec, header, "external")), "bad")
    for key, value in [("cycles", True), ("cycles", 2), ("initial", float("nan")), ("rows", [])]:
        h = deepcopy(header)
        h["stages"][key] = value
        with pytest.raises(ValueError):
            Capture(BytesIO(framing.header(spec, h, "synthetic")), "bad")
    for idx, value in enumerate([1, -0.001, 0, 100, -1]):
        h = deepcopy(axis)
        h["rows"][1][idx] = value
        with pytest.raises(ValueError):
            parse("STEP", h)
    with pytest.raises(ValueError, match="接通"):
        resolve_stages(row("step", electrode="off"))
    with pytest.raises(ValueError, match="5,000,000"):
        resolve_stages(row("ca", pulse=1000, fast=1e-6, count=320))
